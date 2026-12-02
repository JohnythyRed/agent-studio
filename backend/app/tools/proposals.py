"""Approval queue tools: agents propose what should leave the app; a person decides (proposals.py)."""

import asyncio
import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select

from .. import proposals, records
from ..db import SessionLocal
from ..models import Proposal, Room
from ..plugins import register_tool
from .base import Tool, ToolContext, ToolError, truncate


def _family(db, room_id: str) -> list[str]:
    """All rooms of the room's tree (they share records, so they see each other's proposals)."""
    top = records.owner(db, room_id)
    ids, frontier = [top], [top]
    while frontier:
        frontier = list(db.scalars(select(Room.id).where(Room.parent_room_id.in_(frontier))))
        ids += [i for i in frontier if i not in ids]
    return ids


def _propose(room_id: str, run_id: str, agent: str, args: dict[str, Any]) -> str:
    items = args.get("items") or []
    if not isinstance(items, list) or not items:
        raise ToolError("Give items: a list of proposals")
    out = []
    with SessionLocal() as db:
        for raw in items[:50]:
            if not isinstance(raw, dict):
                continue
            try:
                p = proposals.create(
                    db,
                    room_id,
                    str(raw.get("kind") or ""),
                    str(raw.get("title") or ""),
                    raw.get("payload") or {},
                    raw.get("sources"),
                    raw.get("record"),
                    run_id,
                    agent,
                )
                out.append(f"queued {p.id}: {p.title}")
            except (proposals.ProposalError, records.RecordError) as exc:
                out.append(f"NOT queued '{raw.get('title', '')}': {exc}")
        db.commit()
    return "\n".join(out) + "\nNothing is sent until a person approves it on the Approvals page."


def _find(room_id: str, args: dict[str, Any]) -> str:
    with SessionLocal() as db:
        q = select(Proposal).where(Proposal.room_id.in_(_family(db, room_id)))
        if args.get("status"):
            q = q.where(Proposal.status.in_(list(args["status"])))
        if args.get("kind"):
            q = q.where(Proposal.kind == args["kind"])
        if args.get("record_key"):
            key = records.norm_key(str(args["record_key"]))
            rows = [p for p in db.scalars(q) if p.record and records.norm_key(p.record.get("key", "")) == key]
        else:
            rows = list(db.scalars(q.order_by(Proposal.created_at.desc()).limit(int(args.get("limit") or 50))))
        if not rows:
            return "No matching proposals."
        now = datetime.now(UTC)
        lines = []
        for p in rows:
            when = p.decided_at or p.created_at
            age = (now - when.replace(tzinfo=when.tzinfo or UTC)).days
            extra = {k: p.payload.get(k) for k in ("to", "subject") if p.payload.get(k)}
            lines.append(
                f"{p.id} [{p.status}, {age} d ago] {p.kind}: {p.title}"
                + (f" | record {p.record.get('table')}: {p.record.get('key')}" if p.record else "")
                + (f" | {json.dumps(extra, ensure_ascii=False)}" if extra else "")
                + (f" | note: {p.note}" if p.note else "")
                + (f" | result: {p.result}" if p.result else "")
            )
        return truncate("\n".join(lines), 40000)


def _unsubscribe(address: str, reason: str) -> str:
    with SessionLocal() as db:
        try:
            new = proposals.suppress(db, address, reason)
        except proposals.ProposalError as exc:
            raise ToolError(str(exc)) from exc
        # pending e-mails to them are withdrawn
        for p in db.scalars(select(Proposal).where(Proposal.kind == "email", Proposal.status == "pending")):
            if any(proposals._norm(a) == proposals._norm(address) for a in p.payload.get("to", [])):
                p.status, p.result = "rejected", "Recipient opted out"
        db.commit()
    return ("Added" if new else "Already") + f" on the do-not-contact list: {address}. They never get an e-mail again."


@register_tool
class Propose(Tool):
    name = "propose"
    description = (
        "Put things that would leave the app into the approval queue: e-mails, replies to reviews, social posts, "
        "price changes, offers, calendar entries, exports. A person approves, edits or rejects each; only an "
        "approved e-mail is sent (through the e-mail connector). Never claim something was sent – it was queued. "
        "Each item: kind (email | review_reply | post | price_change | offer | calendar | export | other), title, "
        "payload (email: {to, subject, body, attachments: [workspace paths], connector?, draft_only?}; others: any "
        "object with "
        "the text/values), sources ([{title, url}] for the facts used) and record ({table, key}) of the lead it "
        "belongs to."
    )
    label = {"cs": "Navrhnout ke schválení", "en": "Propose for approval"}
    parameters = {
        "type": "object",
        "properties": {
            "items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "kind": {"type": "string", "enum": list(proposals.KINDS)},
                        "title": {"type": "string"},
                        "payload": {"type": "object"},
                        "sources": {"type": "array", "items": {"type": "object"}},
                        "record": {"type": "object"},
                    },
                    "required": ["kind", "title", "payload"],
                },
            }
        },
        "required": ["items"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        if not ctx.room_id:
            raise ToolError("Proposals belong to a room")
        return await asyncio.to_thread(_propose, ctx.room_id, ctx.run_id, ctx.agent_name, args)


@register_tool
class ProposalsFind(Tool):
    name = "proposals_find"
    description = (
        "See proposals of this room tree and what the person decided: status pending / approved / rejected / sent "
        "/ failed, their note, and how many days ago. Use it for follow-ups (sent N days ago, no reply yet) and to "
        "learn from rejections."
    )
    label = {"cs": "Návrhy: stav", "en": "Proposals: status"}
    parameters = {
        "type": "object",
        "properties": {
            "status": {"type": "array", "items": {"type": "string", "enum": list(proposals.STATUSES)}},
            "kind": {"type": "string"},
            "record_key": {"type": "string", "description": "Only proposals of this record (lead)"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 200},
        },
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        if not ctx.room_id:
            raise ToolError("Proposals belong to a room")
        return await asyncio.to_thread(_find, ctx.room_id, args)


@register_tool
class EmailUnsubscribe(Tool):
    name = "email_unsubscribe"
    description = (
        "Put an e-mail address on the do-not-contact list forever (they replied 'odhlásit', 'nepište mi' or "
        "similar). Pending e-mails to them are withdrawn."
    )
    label = {"cs": "Odhlásit adresu z oslovování", "en": "Opt an address out"}
    parameters = {
        "type": "object",
        "properties": {"address": {"type": "string"}, "reason": {"type": "string"}},
        "required": ["address"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        return await asyncio.to_thread(_unsubscribe, str(args.get("address") or ""), str(args.get("reason") or ""))
