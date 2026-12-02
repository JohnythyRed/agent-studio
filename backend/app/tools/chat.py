"""chat_post: an agent posts a message to the room's chat channels (Slack, Discord, Teams).

It goes to each enabled channel's summary channel (`post_to`). Meant for runs nobody started from the chat
(schedules, webhooks): when the run itself came from a channel, its answer is posted there anyway, so that
channel is skipped.
"""

from typing import Any

from sqlalchemy import select

from ..db import SessionLocal
from ..models import Channel, Run
from ..plugins import register_tool
from .base import Tool, ToolContext, ToolError

MAX_CHARS = 30000


@register_tool
class ChatPost(Tool):
    name = "chat_post"
    description = (
        "Post a message to the room's chat channels (Discord/Slack/Teams). Use it to deliver a result of a run "
        "nobody started from the chat (e.g. a scheduled one); long messages are split automatically. Markdown "
        "as the chat app understands it (**bold**, bullet lists, links)."
    )
    label = {"cs": "Zpráva do chatu (Discord/Slack/Teams)", "en": "Post to chat (Discord/Slack/Teams)"}
    parameters = {
        "type": "object",
        "properties": {"text": {"type": "string"}},
        "required": ["text"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        from ..channels.base import ChannelError
        from ..channels.service import adapter_for

        text = str(args.get("text") or "").strip()
        if not text:
            raise ToolError("The message is empty")
        if len(text) > MAX_CHARS:
            raise ToolError(f"The message is too long (max {MAX_CHARS} characters) – shorten it")
        with SessionLocal() as db:
            run = db.get(Run, ctx.run_id)
            source = (run.trigger or {}).get("channel_id") if run else None
            channels = list(
                db.scalars(select(Channel).where(Channel.room_id == ctx.room_id, Channel.enabled.is_(True)))
            )
            for c in channels:
                db.expunge(c)
        if not channels:
            raise ToolError("This room has no chat channel – the user reads the answer in the app")
        posted, notes = [], []
        for c in channels:
            label = f"{c.kind} {c.name}".strip()
            if c.id == source:
                notes.append(f"{label}: skipped – this run came from there, the final answer is posted there")
                continue
            try:
                await adapter_for(c).post_to_channel(text)
                posted.append(label)
            except ChannelError as exc:
                notes.append(f"{label}: {exc}")
        if not posted and not any("skipped" in n for n in notes):
            raise ToolError("Not posted: " + "; ".join(notes))
        return "; ".join(([f"Posted to {', '.join(posted)}"] if posted else []) + notes)
