"""Custom tools (custom_tools.py): define, test and share HTTP / Python tools without code.

Area `custom_tools` (itemized): view = see a tool and give it to agents you may edit; edit = change it.
Secrets are write-only. Private-network targets only for server-level editors.
"""

import json

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import custom_tools as ct
from ..access import Principal
from ..config import get_settings
from ..db import get_db
from ..models import Agent, CustomTool, Room
from ..names import ensure_unique
from ..plugins import TOOLS
from ..security import encrypt_secret
from ..tools.base import ToolContext, ToolError
from .auth import current, require_auth

router = APIRouter(prefix="/api/custom-tools", tags=["custom-tools"], dependencies=[Depends(require_auth)])


class CustomToolIn(BaseModel):
    name: str = Field(min_length=3, max_length=48)
    label: str = Field("", max_length=200)
    description: str = Field("", max_length=4000)
    kind: str = "http"
    params: list[dict] = Field(default_factory=list)
    config: dict = Field(default_factory=dict)
    # Secrets by name: a value replaces it, "" removes it, left out keeps it.
    secrets: dict[str, str] | None = None
    requires_approval: bool = True
    allow_private: bool = False
    enabled: bool = True


class TestIn(BaseModel):
    arguments: dict = Field(default_factory=dict)
    room_id: str | None = None


def _used_by(db: Session, tool_id: str) -> list[dict]:
    key = f"custom:{tool_id}"
    out = []
    for agent in db.scalars(select(Agent)):
        if any(t.get("name") == key for t in agent.tools or []):
            room = db.get(Room, agent.room_id)
            out.append(
                {
                    "agent_id": agent.id,
                    "agent_name": agent.name,
                    "room_id": agent.room_id,
                    "room_name": room.name if room else "",
                }
            )
    return out


def _out(db: Session, tool: CustomTool, p: Principal, detail: bool = False) -> dict:
    out = {
        "id": tool.id,
        "name": tool.name,
        "label": tool.label,
        "description": tool.description,
        "kind": tool.kind,
        "params": tool.params or [],
        "schema": ct.schema_for(tool.params or []),
        "config": tool.config or {},
        "secret_names": sorted(ct.secrets_of(tool)),
        "requires_approval": tool.requires_approval,
        "allow_private": tool.allow_private,
        "enabled": tool.enabled,
        "version": tool.version,
        "created_by": tool.created_by,
        "updated_at": tool.updated_at,
        "can_edit": p.can("custom_tools", "edit", tool.id),
    }
    if detail:
        out["used_by"] = [u for u in _used_by(db, tool.id) if p.can("rooms", "view", u["room_id"])]
    return out


def _tool(db: Session, p: Principal, tool_id: str, level: str = "view") -> CustomTool:
    tool = db.get(CustomTool, tool_id)
    if tool is None or not p.can("custom_tools", "view", tool.id):
        raise HTTPException(404, "Tool not found")
    if level == "edit":
        p.require("custom_tools", "edit", tool.id)
    return tool


@router.get("")
def list_tools(p: Principal = Depends(current), db: Session = Depends(get_db)):
    rows = db.scalars(select(CustomTool).order_by(CustomTool.name))
    return [_out(db, t, p) for t in rows if p.can("custom_tools", "view", t.id)]


@router.get("/{tool_id}")
def get_tool(tool_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    return _out(db, _tool(db, p, tool_id), p, detail=True)


def _apply(db: Session, tool: CustomTool, body: CustomToolIn, p: Principal) -> None:
    name = body.name.strip()
    if not ct.NAME.match(name):
        raise HTTPException(400, "The name is for the model: lowercase letters, digits and _, starting with a letter")
    if name in TOOLS:
        raise HTTPException(409, f"'{name}' is a built-in tool")
    ensure_unique(db, CustomTool.name, name, exclude_id=tool.id, what="tool")
    if body.kind not in ct.KINDS:
        raise HTTPException(400, "The kind is http or python")
    secrets = ct.secrets_of(tool)
    try:
        if body.secrets is not None:
            for key, value in ct.check_secret_names(body.secrets).items():
                if value:
                    secrets[key] = value
                else:
                    secrets.pop(key, None)
        params = ct.check_params(body.params)
        config = ct.check_config(body.kind, body.config, params, set(secrets))
    except ct.CustomToolError as exc:
        raise HTTPException(400, str(exc)) from exc
    # Reaching this machine or the LAN is a server-level right (like connectors and MCP over stdio).
    if body.allow_private and not tool.allow_private and not p.server_level("custom_tools", "edit"):
        raise HTTPException(403, "Private-network targets are only for trusted buildings")
    tool.name, tool.label, tool.description = name, body.label.strip(), body.description.strip()
    tool.kind, tool.params, tool.config = body.kind, params, config
    tool.secret = encrypt_secret(json.dumps(secrets)) if secrets else None
    tool.requires_approval, tool.allow_private, tool.enabled = body.requires_approval, body.allow_private, body.enabled


@router.post("", status_code=201)
def create_tool(body: CustomToolIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    p.require("custom_tools", "edit")
    tool = CustomTool(created_by=p.user_id, version=1)
    _apply(db, tool, body, p)
    db.add(tool)
    db.commit()
    return _out(db, tool, p, detail=True)


@router.put("/{tool_id}")
def update_tool(tool_id: str, body: CustomToolIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    tool = _tool(db, p, tool_id, "edit")
    _apply(db, tool, body, p)
    db.commit()
    return _out(db, tool, p, detail=True)


@router.delete("/{tool_id}", status_code=204)
def delete_tool(tool_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """The tool goes; agents that had it simply no longer get it."""
    tool = _tool(db, p, tool_id, "edit")
    key = f"custom:{tool.id}"
    for agent in db.scalars(select(Agent)):
        if any(t.get("name") == key for t in agent.tools or []):
            agent.tools = [t for t in agent.tools if t.get("name") != key]
    db.delete(tool)
    db.commit()


@router.post("/{tool_id}/test")
async def test_tool(tool_id: str, body: TestIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """Runs the tool once with the given arguments (Python tools in a room's workspace you may use)."""
    tool = _tool(db, p, tool_id, "edit")
    workspace = get_settings().workspaces_dir / f"_tooltest-{tool.id}"
    if body.room_id:
        if db.get(Room, body.room_id) is None or not p.can("rooms", "use", body.room_id):
            raise HTTPException(404, "Room not found")
        workspace = get_settings().workspaces_dir / body.room_id
    workspace.mkdir(parents=True, exist_ok=True)
    ctx = ToolContext(workspace=workspace, run_id="test", agent_id="", agent_name="test", user_id=p.user_id)
    snap = ct.snapshot(tool)
    try:
        result = await ct.execute(snap, body.arguments, ctx)
    except ToolError as exc:
        return {"ok": False, "result": str(exc)}
    return {"ok": True, "result": result}
