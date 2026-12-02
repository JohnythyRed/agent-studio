"""Conversations, sending messages, live run events (SSE), approvals and cancelling."""

import asyncio
import json

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import buildings, trash, webhooks
from ..access import Principal
from ..config import get_settings
from ..db import get_db
from ..engine.bus import bus
from ..engine.runner import manager
from ..models import Conversation, Message, Room, Run, RunEvent, RunUsage
from ..security import encrypt_secret
from ..tools.base import ToolError, safe_path
from .auth import current, require_auth
from .guards import can_see_conversation, conversation_for, run_for
from .schemas import (
    ApprovalDecision,
    ConversationIn,
    ConversationOut,
    MessageOut,
    QuestionAnswer,
    RunOut,
    SendMessage,
    ToggleApprovals,
)

router = APIRouter(prefix="/api", tags=["runs"], dependencies=[Depends(require_auth)])


def _db_event(e: RunEvent) -> dict:
    data = dict(e.data or {})
    agent_name = data.pop("_agent_name", None)
    return {
        "seq": e.seq,
        "type": e.type,
        "run_id": e.run_id,
        "agent_id": e.agent_id,
        "agent_name": agent_name,
        "ts": e.created_at.isoformat(),
        "data": data,
    }


@router.get("/conversations")
def my_conversations(limit: int = 100, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """The caller's own recent conversations across all rooms they may use (newest first), with the room name.

    For simple clients (e.g. the homelab mobile app) that show one list of chats instead of rooms.
    """
    rows = db.execute(
        select(Conversation, Room.name)
        .join(Room, Room.id == Conversation.room_id)
        .where(
            Conversation.user_id == p.user_id,
            Conversation.deleted_at.is_(None),
            Conversation.archived_at.is_(None),
            Room.deleted_at.is_(None),
        )
        .order_by(Conversation.updated_at.desc())
        .limit(max(1, min(limit, 500)))
    ).all()
    return [
        ConversationOut.model_validate(c).model_dump() | {"room_name": name}
        for c, name in rows
        if p.can("rooms", "use", c.room_id)
    ]


@router.get("/conversations/{conv_id}")
def get_conversation(conv_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    conv = conversation_for(db, p, conv_id)
    messages = db.scalars(select(Message).where(Message.conversation_id == conv_id).order_by(Message.created_at)).all()
    runs = db.scalars(select(Run).where(Run.conversation_id == conv_id).order_by(Run.started_at)).all()
    return {
        "conversation": ConversationOut.model_validate(conv),
        "messages": [MessageOut.model_validate(m) for m in messages],
        "runs": [RunOut.model_validate(r).model_dump() | {"active": r.id in manager.active} for r in runs],
    }


@router.patch("/conversations/{conv_id}", response_model=ConversationOut)
def rename_conversation(
    conv_id: str, body: ConversationIn, p: Principal = Depends(current), db: Session = Depends(get_db)
):
    conv = conversation_for(db, p, conv_id)
    conv.title = body.title
    db.commit()
    return conv


@router.delete("/conversations/{conv_id}", status_code=204)
def delete_conversation(conv_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    conv = conversation_for(db, p, conv_id)
    if any(r.conversation_id == conv_id for r in db.scalars(select(Run).where(Run.id.in_(list(manager.active))))):
        raise HTTPException(409, "Stop the running task first")
    trash.trash(conv, p.user_id)  # restorable for 30 days
    db.commit()


@router.post("/conversations/{conv_id}/messages", status_code=202)
async def send_message(conv_id: str, body: SendMessage, p: Principal = Depends(current), db: Session = Depends(get_db)):
    conv = conversation_for(db, p, conv_id)
    p.require("rooms", "use", conv.room_id)
    if why := trash.unavailable(db.get(Room, conv.room_id)):
        raise HTTPException(409, why)
    callback = None
    if body.callback_url:
        if not webhooks.valid_url(body.callback_url):
            raise HTTPException(400, "callback_url must be an http(s) URL")
        # Calling into this machine or the local network is for room editors only (no SSRF via 'use').
        if webhooks.is_private_url(body.callback_url) and not p.can("rooms", "edit", conv.room_id):
            raise HTTPException(400, "callback_url points to a private address")
        callback = {"url": body.callback_url}
        if body.callback_secret:
            callback["secret_enc"] = encrypt_secret(body.callback_secret)
    workspace = get_settings().workspaces_dir / conv.room_id
    for ref in body.attachments:
        try:
            if not safe_path(workspace, ref.path).is_file():
                raise HTTPException(400, f"Attachment {ref.name} not found")
        except ToolError as exc:
            raise HTTPException(400, str(exc)) from exc
    db.close()
    try:
        run_id = await manager.start(
            conv_id, body.text, [a.model_dump() for a in body.attachments], user_id=p.user_id, callback=callback
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"run_id": run_id}


@router.get("/runs/{run_id}")
def get_run(run_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    run = run_for(db, p, run_id)
    events = db.scalars(select(RunEvent).where(RunEvent.run_id == run_id).order_by(RunEvent.seq)).all()
    ctx = manager.active.get(run_id)
    return {
        "run": RunOut.model_validate(run),
        "active": ctx is not None,
        "approvals_enabled": ctx.approvals_enabled if ctx else None,
        "events": [_db_event(e) for e in events],
    }


@router.get("/runs/{run_id}/usage")
def run_usage(run_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """Cost breakdown of one run per agent, model and routing role."""
    run_for(db, p, run_id)
    from .system import usage_breakdown

    return usage_breakdown(db, RunUsage.run_id == run_id)


@router.get("/runs/{run_id}/stream")
async def stream_run(
    run_id: str, request: Request, after: int = 0, p: Principal = Depends(current), db: Session = Depends(get_db)
):
    """Server-sent events: replays events after `after`, then streams live ones."""
    run_for(db, p, run_id)
    ctx = manager.active.get(run_id)
    stored = None
    if ctx is None:
        stored = [
            _db_event(e)
            for e in db.scalars(
                select(RunEvent).where(RunEvent.run_id == run_id, RunEvent.seq > after).order_by(RunEvent.seq)
            )
        ]
    db.close()

    def fmt(event: dict) -> str:
        return f"id: {event['seq']}\nevent: run\ndata: {json.dumps(event, default=str)}\n\n"

    async def gen():
        if ctx is None:
            for e in stored or []:
                yield fmt(e)
            yield "event: end\ndata: {}\n\n"
            return
        queue = ctx.subscribe()
        try:
            last = after
            for e in list(ctx.events):
                if e["seq"] > last:
                    last = e["seq"]
                    yield fmt(e)
            while True:
                if ctx.done and queue.empty():
                    break
                try:
                    e = await asyncio.wait_for(queue.get(), timeout=15)
                except TimeoutError:
                    if await request.is_disconnected():
                        return
                    yield ": keep-alive\n\n"
                    continue
                if e["seq"] > last:
                    last = e["seq"]
                    yield fmt(e)
                if e["type"] == "run_finished":
                    break
            yield "event: end\ndata: {}\n\n"
        finally:
            ctx.unsubscribe(queue)

    return StreamingResponse(
        gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


@router.get("/events/stream")
async def stream_notifications(request: Request, p: Principal = Depends(current)):
    """App-wide SSE feed for browser notifications: approvals, questions and finished runs you can see."""
    queue = bus.subscribe()

    building = buildings.current().id

    def visible(item: dict) -> bool:
        # The feed is shared by all buildings: only this building's events, and own notifications.
        if item.get("building_id") != building:
            return False
        if item["type"] == "inbox":
            return item.get("user_id") == p.user_id
        conv = Conversation(room_id=item["room_id"], user_id=item.get("user_id"))
        return can_see_conversation(p, conv)

    async def gen():
        try:
            yield ": connected\n\n"
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=15)
                except TimeoutError:
                    if await request.is_disconnected():
                        return
                    yield ": keep-alive\n\n"
                    continue
                if visible(item):
                    yield f"event: notify\ndata: {json.dumps(item, default=str)}\n\n"
        finally:
            bus.unsubscribe(queue)

    return StreamingResponse(
        gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


@router.post("/runs/{run_id}/cancel")
def cancel_run(run_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    run_for(db, p, run_id)
    return {"ok": manager.cancel(run_id)}


@router.post("/runs/{run_id}/approvals/{approval_id}")
def decide_approval(
    run_id: str,
    approval_id: str,
    body: ApprovalDecision,
    p: Principal = Depends(current),
    db: Session = Depends(get_db),
):
    run_for(db, p, run_id)
    if not manager.resolve_approval(run_id, approval_id, body.approved):
        raise HTTPException(404, "No pending approval with this id")
    return {"ok": True}


@router.post("/runs/{run_id}/questions/{question_id}")
def answer_question(
    run_id: str, question_id: str, body: QuestionAnswer, p: Principal = Depends(current), db: Session = Depends(get_db)
):
    run_for(db, p, run_id)
    ctx = manager.active.get(run_id)
    if ctx is None or not ctx.answer_question(question_id, body.answer):
        raise HTTPException(404, "No open question with this id")
    return {"ok": True}


@router.post("/runs/{run_id}/approvals_enabled")
def toggle_approvals(
    run_id: str, body: ToggleApprovals, p: Principal = Depends(current), db: Session = Depends(get_db)
):
    """Switch approvals on/off for a running task. Switching off approves anything pending."""
    run_for(db, p, run_id)
    ctx = manager.active.get(run_id)
    if ctx is None:
        raise HTTPException(404, "Run is not active")
    ctx.approvals_enabled = body.enabled
    if not body.enabled:
        for approval_id in ctx.pending_approvals:
            ctx.resolve_approval(approval_id, True)
    return {"ok": True, "approvals_enabled": ctx.approvals_enabled}


@router.get("/pending")
def pending(p: Principal = Depends(current), db: Session = Depends(get_db)):
    """Everything waiting for you: approvals and agents' questions in running runs, tasks to review."""
    from ..models import Room, Task

    items = []
    for run_id, ctx in list(manager.active.items()):
        if not ctx.pending or ctx.done:
            continue
        run = db.get(Run, run_id)
        conv = db.get(Conversation, run.conversation_id) if run else None
        if conv is None or not can_see_conversation(p, conv) or not p.can("rooms", "use", conv.room_id):
            continue
        room = db.get(Room, conv.room_id)
        for entry in list(ctx.pending.values()):
            items.append(
                {
                    **entry,
                    "run_id": run_id,
                    "conversation_id": conv.id,
                    "conversation_title": conv.title,
                    "room_id": conv.room_id,
                    "room_name": room.name if room else "",
                }
            )
    items.sort(key=lambda x: x["at"])
    visible = p.ids("rooms", "use")
    stmt = select(Task).where(
        Task.status == "review", Task.deleted_at.is_(None), Task.room_id.not_in(p.hidden_rooms or {""})
    )
    if visible is not None:
        stmt = stmt.where(Task.room_id.in_(visible or {""}))
    reviews = []
    for task in db.scalars(stmt.order_by(Task.updated_at)):
        if p.can("rooms", "edit", task.room_id) or p.user_id in (task.created_by, task.worked_by):
            room = db.get(Room, task.room_id)
            reviews.append(
                {
                    "kind": "review",
                    "id": task.id,
                    "title": task.title,
                    "result": task.result[:4000],
                    "room_id": task.room_id,
                    "room_name": room.name if room else "",
                    "conversation_id": task.conversation_id,
                    "updated_at": task.updated_at,
                }
            )
    return {"items": items, "reviews": reviews}
