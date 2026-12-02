"""App-wide feed of the events worth a notification (approvals, questions, finished runs)."""

import asyncio
from typing import Any

NOTIFY_EVENTS = {"approval_required", "question_asked", "run_finished"}
PREVIEW_CHARS = 300


class EventBus:
    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue] = set()

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=200)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subscribers.discard(q)

    def publish(self, item: dict[str, Any]) -> None:
        for q in list(self._subscribers):
            if q.full():  # a stalled client must not grow memory forever
                continue
            q.put_nowait(item)


bus = EventBus()


def notification(ctx, event: dict[str, Any]) -> dict[str, Any] | None:
    """The slim version of a run event sent to the global feed."""
    if event["type"] not in NOTIFY_EVENTS:
        return None
    d = event["data"]
    if event["type"] == "approval_required":
        detail = {"tool": d.get("tool")}
    elif event["type"] == "question_asked":
        detail = {"question": str(d.get("question", ""))[:PREVIEW_CHARS]}
    else:
        detail = {
            "status": d.get("status"),
            "answer": str(d.get("answer") or "")[:PREVIEW_CHARS],
            "error": d.get("error"),
        }
    return {
        "type": event["type"],
        "building_id": ctx.building_id,
        "run_id": ctx.run_id,
        "room_id": ctx.room_id,
        "room_name": ctx.room_name,
        "conversation_id": ctx.conversation_id,
        "user_id": ctx.user_id,
        "agent_name": event["agent_name"],
        "ts": event["ts"],
        **detail,
    }
