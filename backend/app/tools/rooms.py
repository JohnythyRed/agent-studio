"""Handing a task to a sub-room: the only way rooms talk to each other (top-down)."""

from typing import Any

from sqlalchemy import select

from ..models import Room
from ..plugins import register_tool
from .base import Tool, ToolContext, ToolError

MAX_DEPTH = 4  # nested delegations: room → sub-room → … at most this deep


@register_tool
class DelegateToRoom(Tool):
    name = "delegate_to_room"
    description = (
        "Hand a self-contained task to one of the sub-rooms (another team with its own agents, tools and "
        "knowledge) and wait for its final answer. Give the full context: the sub-room sees only this task."
    )
    label = {"cs": "Delegovat do podřízeného pokoje", "en": "Delegate to sub-room"}
    parameters = {
        "type": "object",
        "properties": {
            "room": {"type": "string", "description": "Name of the sub-room"},
            "task": {"type": "string", "description": "The complete task with all context it needs"},
        },
        "required": ["room", "task"],
    }

    def __init__(self, children: dict[str, str] | None = None) -> None:
        # sub-room name -> id; filled per room by bind()
        self.children = children or {}

    def bind(self, db, room) -> Tool | None:
        if room is None:
            return None
        rooms = db.scalars(select(Room).where(Room.parent_room_id == room.id).order_by(Room.name)).all()
        if not rooms:
            return None
        bound = DelegateToRoom({r.name: r.id for r in rooms})
        listing = "\n".join(f"- {r.name}: {r.description or '(no description)'}" for r in rooms)
        bound.description = f"{self.description}\n\nSub-rooms:\n{listing}"
        bound.parameters = {
            **self.parameters,
            "properties": {
                **self.parameters["properties"],
                "room": {"type": "string", "enum": [r.name for r in rooms], "description": "Name of the sub-room"},
            },
        }
        return bound

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        from ..engine.runner import manager

        room_id = self.children.get(str(args.get("room", "")).strip())
        if room_id is None:
            raise ToolError(f"Unknown sub-room. Choose one of: {', '.join(self.children)}")
        task = str(args.get("task") or "").strip()
        if not task:
            raise ToolError("The task is empty")
        try:
            result = await manager.run_child(ctx.run_id, room_id, task, ctx.span, ctx.call_id)
        except (RuntimeError, LookupError) as exc:
            raise ToolError(str(exc)) from exc
        if result["status"] != "completed":
            raise ToolError(f"The sub-room run ended with status {result['status']}: {result['error'] or '-'}")
        files = "".join(f"\n- {f['path']}" for f in result["files"])
        note = f"\n\n(Files written in the sub-room's workspace:{files})" if files else ""
        return (result["answer"] or "(no answer)") + note
