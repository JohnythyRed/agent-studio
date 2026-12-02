"""Records tools: agents keep track of things across runs in the room's tables (records.py)."""

import asyncio
from typing import Any

from sqlalchemy.exc import IntegrityError

from .. import records
from ..db import SessionLocal
from ..plugins import register_tool
from .base import Tool, ToolContext, ToolError, truncate


def _save(room_id: str, run_id: str, args: dict[str, Any]) -> str:
    for attempt in range(3):
        with SessionLocal() as db:
            try:
                out = records.save(
                    db,
                    records.owner(db, room_id),
                    args.get("table"),
                    args.get("items") or [],
                    args.get("if_exists") or "merge",
                    run_id,
                )
                db.commit()
                break
            except records.RecordError as exc:
                raise ToolError(str(exc)) from exc
            except IntegrityError:
                # Two agents of a workflow saved the same key (or took the same number) at once: try again.
                db.rollback()
                if attempt == 2:
                    raise ToolError("The records are busy – try again") from None
    new = sum(1 for o in out if o["outcome"] == "new")
    lines = [f"{new} new, {len(out) - new} already recorded:"]
    lines += [f"#{o['number']} {o['outcome']} [{o['status'] or '-'}] {o['key']}" for o in out]
    return "\n".join(lines)


def _find(room_id: str, args: dict[str, Any]) -> str:
    with SessionLocal() as db:
        room_id = records.owner(db, room_id)
        if not args.get("table"):
            items = records.tables(db, room_id)
            if not items:
                return "This room has no records yet."
            return "\n".join(
                f"{t['name']}: {t['count']} rows ("
                + ", ".join(f"{s or '-'}: {n}" for s, n in t["statuses"].items())
                + ")"
                for t in items
            )
        status = args.get("status")
        if isinstance(status, str):
            status = [status]
        try:
            total, rows = records.query(
                db,
                room_id,
                args["table"],
                numbers=args.get("numbers"),
                keys=args.get("keys"),
                status=status,
                text=str(args.get("text") or ""),
                since=str(args.get("since") or ""),
                limit=int(args.get("limit") or 50),
                offset=int(args.get("offset") or 0),
            )
        except (records.RecordError, ValueError, TypeError) as exc:
            raise ToolError(str(exc)) from exc
        if not rows:
            return f"No matching rows (table {args['table']})."
        head = f"{total} matching rows" + (f", showing {len(rows)}" if total > len(rows) else "") + ":"
        return truncate("\n\n".join([head, *(records.as_text(r) for r in rows)]), 60000)


@register_tool
class RecordsSave(Tool):
    name = "records_save"
    description = (
        "Save rows to one of the room's record tables (kept across runs, visible to the user in the room; rooms of "
        "one room tree share the tables). "
        "Each item has a key that identifies the thing (e.g. 'Company | Job title | City'), optional status and "
        "data (an object). Keys are compared ignoring case, accents, punctuation and spaces: an existing row is "
        "updated (data merged) – the result tells which rows are new and gives every row its number (#12)."
    )
    label = {"cs": "Evidence: uložit záznamy", "en": "Records: save"}
    parameters = {
        "type": "object",
        "properties": {
            "table": {"type": "string", "description": "Table name, e.g. positions"},
            "items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "key": {"type": "string"},
                        "status": {"type": "string"},
                        "data": {"type": "object"},
                    },
                    "required": ["key"],
                },
            },
            "if_exists": {
                "type": "string",
                "enum": ["merge", "replace", "skip"],
                "description": "merge (default) adds to the existing data, replace overwrites it, skip leaves it",
            },
        },
        "required": ["table", "items"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        if not ctx.room_id:
            raise ToolError("Records belong to a room")
        return await asyncio.to_thread(_save, ctx.room_id, ctx.run_id, args)


@register_tool
class RecordsFind(Tool):
    name = "records_find"
    description = (
        "Look up rows in the room's record tables, newest first. Without a table it lists the tables with their "
        "row counts per status. Filter by numbers, keys (normalised match), status, text (all words must occur in "
        "the key or data) and since (YYYY-MM-DD or 7d). Use it to check what is already known before saving."
    )
    label = {"cs": "Evidence: hledat záznamy", "en": "Records: find"}
    parameters = {
        "type": "object",
        "properties": {
            "table": {"type": "string"},
            "numbers": {"type": "array", "items": {"type": "integer"}},
            "keys": {"type": "array", "items": {"type": "string"}},
            "status": {"type": "array", "items": {"type": "string"}},
            "text": {"type": "string"},
            "since": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 500},
            "offset": {"type": "integer", "minimum": 0},
        },
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        if not ctx.room_id:
            raise ToolError("Records belong to a room")
        return await asyncio.to_thread(_find, ctx.room_id, args)
