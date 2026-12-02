"""Agents. Every agent belongs to one room; the room's manager cannot be deleted."""

import copy

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..access import Principal
from ..db import get_db
from ..models import (
    Agent,
    AgentVersion,
    Connector,
    Credential,
    CustomTool,
    McpServer,
    PromptCategory,
    PromptSnippet,
    Room,
    Skill,
    User,
)
from ..names import check_capacity, ensure_unique
from ..plugins import PROVIDERS, TOOLS
from ..prompts import allowed as prompt_allowed
from ..prompts import compose as compose_prompt
from ..settings_store import get_setting
from ..skills import prompt_section, skills_for
from ..team import copy_agent, next_position
from ..variables import placeholders, render, room_variables
from ..versions import VERSION_FIELDS, changed_fields
from .auth import current, require_auth
from .guards import room_for
from .schemas import AgentCopy, AgentIn, AgentOrder, AgentOut

router = APIRouter(prefix="/api", tags=["agents"], dependencies=[Depends(require_auth)])


def _get(db: Session, agent_id: str, p: Principal, level: str = "view") -> Agent:
    agent = db.get(Agent, agent_id)
    if agent is None or not p.can("rooms", "view", agent.room_id):
        raise HTTPException(404, "Agent not found")
    p.require("rooms", level, agent.room_id)
    return agent


def _out(db: Session, agent: Agent) -> AgentOut:
    room = db.get(Room, agent.room_id)
    out = AgentOut.model_validate(agent)
    out.is_lead = room is not None and room.lead_agent_id == agent.id
    return out


def _key_allowed(db: Session, p: Principal, cred_id: str) -> bool:
    cred = db.get(Credential, cred_id)
    return cred is not None and (cred.room_id is not None or p.can("credentials", "view", cred.id))


def _used_keys(agent: Agent) -> set[str]:
    keys = {agent.credential_id} if agent.credential_id else set()
    keys |= {spec.get("credential_id") for spec in (agent.routing or {}).values() if spec and spec.get("credential_id")}
    return keys


def _apply(db: Session, agent: Agent, body: AgentIn, p: Principal) -> None:
    ensure_unique(
        db, Agent.name, body.name, Agent.room_id == agent.room_id, exclude_id=agent.id, what="agent in this room"
    )
    if body.provider not in PROVIDERS:
        raise HTTPException(400, f"Unknown provider '{body.provider}'")
    unknown = [t.name for t in body.tools if t.name not in TOOLS and not t.name.startswith("custom:")]
    if unknown:
        raise HTTPException(400, f"Unknown tools: {', '.join(unknown)}")
    had = {t.get("name") for t in agent.tools or []}
    for entry in body.tools:
        if entry.name.startswith("custom:"):
            tool_id = entry.name[7:]
            # A custom tool you cannot see cannot be given (one the agent already has may stay).
            if db.get(CustomTool, tool_id) is None or (
                entry.name not in had and not p.can("custom_tools", "view", tool_id)
            ):
                raise HTTPException(400, f"Tool {entry.name} not found")
    for choice in (body.routing.cheap, body.routing.strong):
        if choice and choice.provider not in PROVIDERS:
            raise HTTPException(400, f"Unknown provider '{choice.provider}'")
    already = _used_keys(agent)
    for cred_id in (body.credential_id, *(c.credential_id for c in (body.routing.cheap, body.routing.strong) if c)):
        if not cred_id or cred_id in already:
            continue
        cred = db.get(Credential, cred_id)
        # An agent may use its own room's keys or the global ones you are allowed to see.
        if cred is None or cred.room_id not in (None, agent.room_id):
            raise HTTPException(400, "Credential not found in this room")
        if cred.room_id is None and not p.can("credentials", "view", cred.id):
            raise HTTPException(400, "Credential not found in this room")
    known_servers = {m.get("server_id") for m in agent.mcp or []}
    for entry in body.mcp:
        if db.get(McpServer, entry.server_id) is None:
            raise HTTPException(400, f"MCP server {entry.server_id} not found")
        if entry.server_id not in known_servers and not p.can("mcp", "view", entry.server_id):
            raise HTTPException(400, f"MCP server {entry.server_id} not found")
    known_connectors = {c.get("connector_id") for c in agent.connectors or []}
    for entry in body.connectors:
        if db.get(Connector, entry.connector_id) is None:
            raise HTTPException(400, f"Connector {entry.connector_id} not found")
        if entry.connector_id not in known_connectors and not p.can("connectors", "view", entry.connector_id):
            raise HTTPException(400, f"Connector {entry.connector_id} not found")
    categories = [c for c in dict.fromkeys(body.prompt_categories) if db.get(PromptCategory, c) is not None]
    for sid in body.prompts:
        snippet = db.get(PromptSnippet, sid)
        if snippet is None:
            raise HTTPException(400, f"Prompt {sid} not found")
        if not prompt_allowed(db, snippet, categories):
            raise HTTPException(400, f"The prompt '{snippet.name}' is not for this kind of agent")
    known_skills = set(agent.skills or [])
    for sid in body.skills:
        if db.get(Skill, sid) is None and sid not in known_skills:
            raise HTTPException(400, f"Skill {sid} not found")
    data = body.model_dump()
    data["skills"] = [s for s in dict.fromkeys(body.skills) if db.get(Skill, s) is not None]
    data["prompt_categories"] = categories
    data["prompts"] = list(dict.fromkeys(body.prompts))
    data["tools"] = [t.model_dump() for t in body.tools]
    data["connectors"] = [c.model_dump() for c in body.connectors]
    data["mcp"] = [m.model_dump() for m in body.mcp]
    data["routing"] = {
        role: choice.model_dump()
        for role, choice in (("cheap", body.routing.cheap), ("strong", body.routing.strong))
        if choice and choice.model.strip()
    }
    for key, value in data.items():
        setattr(agent, key, value)


@router.get("/agents", response_model=list[AgentOut])
def list_agents(room_id: str | None = None, p: Principal = Depends(current), db: Session = Depends(get_db)):
    query = select(Agent).order_by(Agent.room_id, Agent.position)
    if room_id:
        query = query.where(Agent.room_id == room_id)
    return [_out(db, a) for a in db.scalars(query) if p.can("rooms", "view", a.room_id)]


@router.get("/rooms/{room_id}/agents", response_model=list[AgentOut])
def room_agents(room_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    room = room_for(db, p, room_id)
    return [_out(db, a) for a in room.agents]


@router.post("/rooms/{room_id}/agents", response_model=AgentOut, status_code=201)
def create_agent(room_id: str, body: AgentIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    room = room_for(db, p, room_id, "edit")
    check_capacity(db, "max_agents")
    agent = Agent(room_id=room.id, position=next_position(db, room.id))
    _apply(db, agent, body, p)
    db.add(agent)
    db.commit()
    return _out(db, agent)


@router.put("/rooms/{room_id}/agents/order", response_model=list[AgentOut])
def reorder(room_id: str, body: AgentOrder, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """Set the team order; the manager always stays first."""
    room = room_for(db, p, room_id, "edit")
    by_id = {a.id: a for a in room.agents}
    if set(body.agent_ids) != set(by_id):
        raise HTTPException(400, "The order must list every agent of the room exactly once")
    ids = [room.lead_agent_id, *[i for i in body.agent_ids if i != room.lead_agent_id]]
    for position, agent_id in enumerate(i for i in ids if i):
        by_id[agent_id].position = position
    db.commit()
    db.refresh(room)
    return [_out(db, a) for a in room.agents]


@router.get("/agents/{agent_id}", response_model=AgentOut)
def get_agent(agent_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    return _out(db, _get(db, agent_id, p))


@router.put("/agents/{agent_id}", response_model=AgentOut)
def update_agent(agent_id: str, body: AgentIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    agent = _get(db, agent_id, p, "edit")
    _apply(db, agent, body, p)
    db.commit()
    return _out(db, agent)


@router.post("/agents/{agent_id}/duplicate", response_model=AgentOut, status_code=201)
def duplicate_agent(agent_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    source = _get(db, agent_id, p, "edit")
    agent = copy_agent(db, source, db.get(Room, source.room_id), name=f"{source.name} (copy)")
    db.commit()
    return _out(db, agent)


@router.post("/agents/{agent_id}/copy", response_model=AgentOut, status_code=201)
def copy_to_room(agent_id: str, body: AgentCopy, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """Copy an agent into another room (the copy is independent of the original)."""
    source = _get(db, agent_id, p)
    agent = copy_agent(db, source, room_for(db, p, body.room_id, "edit"), name=body.name)
    # Global keys travel with the copy only if you may use them yourself.
    if agent.credential_id and not _key_allowed(db, p, agent.credential_id):
        agent.credential_id = None
    for spec in (agent.routing or {}).values():
        if spec.get("credential_id") and not _key_allowed(db, p, spec["credential_id"]):
            spec["credential_id"] = None
    db.commit()
    return _out(db, agent)


@router.delete("/agents/{agent_id}", status_code=204)
def delete_agent(agent_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    agent = _get(db, agent_id, p, "edit")
    room = db.get(Room, agent.room_id)
    if room is not None and room.lead_agent_id == agent.id:
        raise HTTPException(400, "The room's manager cannot be deleted")
    db.delete(agent)
    db.commit()


# --- versions ---------------------------------------------------------------------


def _version(db: Session, agent_id: str, number: int) -> AgentVersion:
    row = db.scalar(select(AgentVersion).where(AgentVersion.agent_id == agent_id, AgentVersion.version == number))
    if row is None:
        raise HTTPException(404, "Version not found")
    return row


@router.get("/agents/{agent_id}/prompt-preview")
def prompt_preview(agent_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """The system prompt as the next run gets it: library prompts added, {{variables}} filled in."""
    agent = _get(db, agent_id, p)
    values = room_variables(db, db.get(Room, agent.room_id), lang=get_setting(db, "language") or "cs")
    text = compose_prompt(db, agent)
    rendered = render(text, values)
    if section := prompt_section(skills_for(db, agent, None)):
        rendered = f"{rendered}\n\n{section}" if rendered else section
    return {"text": rendered, "unknown": [n for n in placeholders(text) if n not in values]}


@router.get("/agents/{agent_id}/versions")
def list_versions(agent_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    _get(db, agent_id, p)
    rows = db.scalars(
        select(AgentVersion).where(AgentVersion.agent_id == agent_id).order_by(AgentVersion.version.desc())
    ).all()
    names = {u.id: u.display_name or u.username for u in db.scalars(select(User))}
    out = []
    for i, row in enumerate(rows):
        previous = rows[i + 1].snapshot if i + 1 < len(rows) else None
        out.append(
            {
                "version": row.version,
                "created_at": row.created_at,
                "user": names.get(row.user_id) if row.user_id else None,
                "note": row.note,
                "changed": changed_fields(previous, row.snapshot),
            }
        )
    return out


@router.get("/agents/{agent_id}/versions/{number}")
def get_version(agent_id: str, number: int, p: Principal = Depends(current), db: Session = Depends(get_db)):
    _get(db, agent_id, p)
    row = _version(db, agent_id, number)
    previous = db.scalar(
        select(AgentVersion)
        .where(AgentVersion.agent_id == agent_id, AgentVersion.version < number)
        .order_by(AgentVersion.version.desc())
        .limit(1)
    )
    return {
        "version": row.version,
        "created_at": row.created_at,
        "snapshot": row.snapshot,
        "previous": previous.snapshot if previous else None,
        "previous_version": previous.version if previous else None,
    }


@router.post("/agents/{agent_id}/versions/{number}/restore", response_model=AgentOut)
def restore_version(agent_id: str, number: int, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """Make an old version current again (saved as a new version, the history stays)."""
    agent = _get(db, agent_id, p, "edit")
    snap = dict(_version(db, agent_id, number).snapshot)
    for key in VERSION_FIELDS:
        if key in snap and (snap[key] is not None or key == "credential_id"):
            setattr(agent, key, copy.deepcopy(snap[key]))
    # Keys or tools that no longer exist (or are not yours to use) are dropped.
    if agent.credential_id and not _key_allowed(db, p, agent.credential_id):
        agent.credential_id = None
    agent.tools = [t for t in agent.tools or [] if t.get("name") in TOOLS]
    agent.mcp = [m for m in agent.mcp or [] if db.get(McpServer, m.get("server_id"))]
    agent.connectors = [c for c in agent.connectors or [] if db.get(Connector, c.get("connector_id"))]
    if agent.provider not in PROVIDERS:
        raise HTTPException(400, f"Provider '{agent.provider}' of that version is not available")
    db.info["version_note"] = f"restored version {number}"
    try:
        db.commit()
    finally:
        db.info.pop("version_note", None)
    return _out(db, agent)
