"""Approval center: decide many approvals at once, and rules that approve a tool without asking."""

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import approvals
from ..access import Principal
from ..db import get_db
from ..engine.runner import manager
from ..models import Agent, Conversation, Room, Run, User
from .auth import current, require_auth
from .guards import can_see_conversation, room_for

router = APIRouter(prefix="/api", tags=["approvals"], dependencies=[Depends(require_auth)])


class Decision(BaseModel):
    run_id: str
    id: str


class BulkIn(BaseModel):
    items: list[Decision] = Field(min_length=1, max_length=200)
    approved: bool


class RuleIn(BaseModel):
    tool: str = Field(min_length=1, max_length=200)
    agent_id: str | None = None
    # Also approve what already waits for this tool in the room's running runs.
    approve_pending: bool = False


def _decidable(db: Session, p: Principal, run_id: str) -> bool:
    run = db.get(Run, run_id)
    conv = db.get(Conversation, run.conversation_id) if run else None
    return bool(conv and can_see_conversation(p, conv) and p.can("rooms", "use", conv.room_id))


@router.post("/approvals/bulk")
def decide_many(body: BulkIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    done, failed = [], []
    for item in body.items:
        ctx = manager.active.get(item.run_id)
        if ctx is None or not _decidable(db, p, item.run_id) or not ctx.resolve_approval(item.id, body.approved):
            failed.append({"run_id": item.run_id, "id": item.id, "error": "No pending approval with this id"})
        else:
            done.append(item.id)
    return {"done": done, "failed": failed}


def _rules_out(db: Session, room: Room) -> list[dict]:
    out = []
    for rule in approvals.rules(room.config):
        agent = db.get(Agent, rule["agent_id"]) if rule.get("agent_id") else None
        user = db.get(User, rule.get("created_by")) if rule.get("created_by") else None
        out.append(
            {
                **rule,
                "agent_name": agent.name if agent else None,
                "created_by_name": (user.display_name or user.username) if user else None,
            }
        )
    return out


def _save(db: Session, room: Room, rules: list[dict]) -> None:
    room.config = {**(room.config or {}), "approval_rules": rules}
    db.commit()
    # Running runs of the room follow the new rules from their next tool call.
    for ctx in list(manager.active.values()):
        if ctx.room_id == room.id:
            ctx.options["approval_rules"] = rules


@router.get("/approval-rules")
def all_rules(p: Principal = Depends(current), db: Session = Depends(get_db)):
    """Rules of every room you can see."""
    out = []
    for room in db.scalars(select(Room).where(Room.deleted_at.is_(None)).order_by(Room.name)):
        if not p.can("rooms", "view", room.id) or not approvals.rules(room.config):
            continue
        out.append(
            {
                "room_id": room.id,
                "room_name": room.name,
                "can_edit": p.can("rooms", "edit", room.id),
                "rules": _rules_out(db, room),
            }
        )
    return out


@router.get("/rooms/{room_id}/approval-rules")
def room_rules(room_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    return _rules_out(db, room_for(db, p, room_id))


@router.post("/rooms/{room_id}/approval-rules", status_code=201)
def add_rule(room_id: str, body: RuleIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    room = room_for(db, p, room_id, "edit")
    if body.agent_id is not None:
        agent = db.get(Agent, body.agent_id)
        if agent is None or agent.room_id != room.id:
            raise HTTPException(400, "Agent not found in this room")
    rules = approvals.rules(room.config)
    if not any(r["tool"] == body.tool and r.get("agent_id") == body.agent_id for r in rules):
        rules.append(
            {
                "id": uuid.uuid4().hex[:12],
                "tool": body.tool,
                "agent_id": body.agent_id,
                "created_by": p.user_id,
                "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
            }
        )
        _save(db, room, rules)
    approved = 0
    if body.approve_pending:
        for ctx in list(manager.active.values()):
            if ctx.room_id != room.id:
                continue
            for entry in list(ctx.pending.values()):
                if (
                    entry.get("kind") == "approval"
                    and entry.get("tool") == body.tool
                    and body.agent_id in (None, entry.get("agent_id"))
                    and ctx.resolve_approval(entry["id"], True)
                ):
                    approved += 1
    return {"rules": _rules_out(db, room), "approved": approved}


@router.delete("/rooms/{room_id}/approval-rules/{rule_id}")
def remove_rule(room_id: str, rule_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    room = room_for(db, p, room_id, "edit")
    rules = approvals.rules(room.config)
    left = [r for r in rules if r.get("id") != rule_id]
    if len(left) == len(rules):
        raise HTTPException(404, "Rule not found")
    _save(db, room, left)
    return {"rules": _rules_out(db, room)}
