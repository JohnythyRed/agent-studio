"""Versions: every real change of an agent, a room's settings or a custom tool is saved as a numbered snapshot.

Hooked into the ORM (before_flush), so every path that creates or edits them – the editor,
copies, templates, the critic generator, imports – is versioned without extra calls.
Agents keep their own table (AgentVersion); rooms and custom tools share ObjectVersion.
"""

import copy
from typing import Any

from sqlalchemy import event, select
from sqlalchemy.orm import Session

from .models import Agent, AgentVersion, CustomTool, ObjectVersion, Room, new_id

# Fields that make up an agent's behaviour (position in the team is not part of a version).
VERSION_FIELDS = (
    "name",
    "description",
    "system_prompt",
    "provider",
    "model",
    "credential_id",
    "params",
    "tools",
    "mcp",
    "connectors",
    "prompt_categories",
    "prompts",
    "skills",
    "routing",
    "max_steps",
    "color",
)

# The request's DB session carries who is acting (api/auth.current() sets session.info["user_id"])
# and an optional note for the next version (session.info["version_note"], e.g. "restored version 3").


def _default(field: str) -> Any:
    """The column default (new objects only get it at INSERT, after before_flush runs)."""
    default = Agent.__table__.c[field].default
    if default is None:
        return None
    return default.arg(None) if default.is_callable else default.arg


def snapshot(agent: Agent) -> dict[str, Any]:
    out = {}
    for f in VERSION_FIELDS:
        value = getattr(agent, f)
        out[f] = copy.deepcopy(value if value is not None else _default(f))
    return out


def changed_fields(old: dict[str, Any] | None, new: dict[str, Any]) -> list[str]:
    if old is None:
        return list(VERSION_FIELDS)
    return [f for f in VERSION_FIELDS if old.get(f) != new.get(f)]


@event.listens_for(Session, "before_flush")
def _version_agents(session: Session, _ctx, _instances) -> None:
    candidates = [o for o in session.new if isinstance(o, Agent)]
    candidates += [o for o in session.dirty if isinstance(o, Agent) and session.is_modified(o)]
    if not candidates:
        return
    with session.no_autoflush:
        for agent in candidates:
            if not agent.id:
                agent.id = new_id()
            snap = snapshot(agent)
            latest = session.scalar(
                select(AgentVersion)
                .where(AgentVersion.agent_id == agent.id)
                .order_by(AgentVersion.version.desc())
                .limit(1)
            )
            if latest is not None and latest.snapshot == snap:
                continue
            number = (latest.version if latest else 0) + 1
            agent.version = number
            session.add(
                AgentVersion(
                    agent_id=agent.id,
                    version=number,
                    snapshot=snap,
                    user_id=session.info.get("user_id"),
                    note=session.info.get("version_note", ""),
                )
            )


# --- rooms and custom tools -------------------------------------------------------------------

# A room's settings (its agents are versioned on their own). Approval rules are left out: they have their own
# endpoints and a restore keeps the current ones.
ROOM_FIELDS = (
    "name",
    "description",
    "strategy",
    "config",
    "limits",
    "approvals_enabled",
    "kb_ids",
    "parent_room_id",
    "floor_id",
)
# The tool's behaviour; its encrypted secrets are not versioned (a restore keeps the current ones).
TOOL_FIELDS = (
    "name",
    "label",
    "description",
    "kind",
    "params",
    "config",
    "requires_approval",
    "allow_private",
    "enabled",
)

TRACKED: dict[type, tuple[str, tuple[str, ...]]] = {
    Room: ("room", ROOM_FIELDS),
    CustomTool: ("custom_tool", TOOL_FIELDS),
}


def object_snapshot(obj: Any) -> dict[str, Any]:
    _, fields = TRACKED[type(obj)]
    table = type(obj).__table__
    out = {}
    for f in fields:
        value = getattr(obj, f)
        if value is None and table.c[f].default is not None:
            default = table.c[f].default
            value = default.arg(None) if default.is_callable else default.arg
        out[f] = copy.deepcopy(value)
    if isinstance(obj, Room) and isinstance(out.get("config"), dict):
        out["config"].pop("approval_rules", None)
    return out


def object_changed(fields: tuple[str, ...], old: dict[str, Any] | None, new: dict[str, Any]) -> list[str]:
    if old is None:
        return list(fields)
    return [f for f in fields if old.get(f) != new.get(f)]


@event.listens_for(Session, "before_flush")
def _version_objects(session: Session, _ctx, _instances) -> None:
    tracked = tuple(TRACKED)
    candidates = [o for o in session.new if isinstance(o, tracked)]
    candidates += [o for o in session.dirty if isinstance(o, tracked) and session.is_modified(o)]
    gone = [o for o in session.deleted if isinstance(o, tracked)]
    if not candidates and not gone:
        return
    with session.no_autoflush:
        for obj in gone:  # deleted for good: its history goes with it
            kind, _ = TRACKED[type(obj)]
            for row in session.scalars(
                select(ObjectVersion).where(ObjectVersion.kind == kind, ObjectVersion.object_id == obj.id)
            ):
                session.delete(row)
        for obj in candidates:
            kind, _ = TRACKED[type(obj)]
            if not obj.id:
                obj.id = new_id()
            snap = object_snapshot(obj)
            latest = session.scalar(
                select(ObjectVersion)
                .where(ObjectVersion.kind == kind, ObjectVersion.object_id == obj.id)
                .order_by(ObjectVersion.version.desc())
                .limit(1)
            )
            if latest is not None and latest.snapshot == snap:
                continue
            number = (latest.version if latest else 0) + 1
            if isinstance(obj, CustomTool):
                obj.version = number
            session.add(
                ObjectVersion(
                    kind=kind,
                    object_id=obj.id,
                    version=number,
                    snapshot=snap,
                    user_id=session.info.get("user_id"),
                    note=session.info.get("version_note", ""),
                )
            )
