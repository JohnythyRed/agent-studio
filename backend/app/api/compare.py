"""Ratings, "run again" and side-by-side comparison of runs."""

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..access import Principal
from ..db import get_db
from ..engine.runner import manager
from ..models import Agent, Conversation, Message, Room, RunUsage
from .auth import current, require_auth
from .guards import run_for
from .schemas import RunOut
from .system import usage_breakdown

router = APIRouter(prefix="/api", tags=["compare"], dependencies=[Depends(require_auth)])

MAX_COMPARE = 6


class RatingIn(BaseModel):
    rating: int | None = Field(None, ge=1, le=5)
    comment: str = Field("", max_length=5000)


@router.put("/runs/{run_id}/rating", response_model=RunOut)
def rate(run_id: str, body: RatingIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    run = run_for(db, p, run_id)
    run.rating = body.rating
    run.rating_comment = body.comment.strip()
    db.commit()
    return RunOut.model_validate(run)


@router.post("/runs/{run_id}/rerun", status_code=202)
async def rerun(run_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """Repeat the run's request in a new conversation (yours) with the same earlier context."""
    run = run_for(db, p, run_id)
    p.require("rooms", "use", run.room_id)
    question = db.scalar(select(Message).where(Message.run_id == run.id, Message.role == "user"))
    conv = db.get(Conversation, run.conversation_id)
    if question is None or conv is None:
        raise HTTPException(400, "The original message of this run no longer exists")
    copy = Conversation(room_id=run.room_id, title=f"↻ {conv.title}"[:300], user_id=p.user_id)
    db.add(copy)
    db.flush()
    earlier = db.scalars(
        select(Message)
        .where(Message.conversation_id == conv.id, Message.created_at < question.created_at)
        .order_by(Message.created_at)
    ).all()
    for m in earlier:
        db.add(
            Message(
                conversation_id=copy.id,
                role=m.role,
                content=m.content,
                agent_id=m.agent_id,
                attachments=list(m.attachments or []),
                created_at=m.created_at,
            )
        )
    db.commit()
    conv_id, text, attachments = copy.id, question.content, list(question.attachments or [])
    db.close()
    try:
        new_id = await manager.start(conv_id, text, attachments, rerun_of=run_id, user_id=p.user_id)
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"run_id": new_id, "conversation_id": conv_id}


@router.get("/compare")
def compare(
    ids: str = Query(..., description="Comma-separated run ids"),
    p: Principal = Depends(current),
    db: Session = Depends(get_db),
):
    run_ids = [i for i in dict.fromkeys(x.strip() for x in ids.split(",")) if i][:MAX_COMPARE]
    out = []
    for run_id in run_ids:
        try:
            run = run_for(db, p, run_id)
        except HTTPException:
            continue  # unknown or not yours to see
        room = db.get(Room, run.room_id)
        msgs = db.scalars(select(Message).where(Message.run_id == run.id)).all()
        question = next((m for m in msgs if m.role == "user"), None)
        answer = next((m for m in msgs if m.role == "assistant"), None)
        author = db.get(Agent, answer.agent_id) if answer and answer.agent_id else None
        duration = (run.finished_at - run.started_at).total_seconds() if run.finished_at else None
        out.append(
            {
                "run": RunOut.model_validate(run),
                "room": {"id": room.id, "name": room.name, "strategy": room.strategy} if room else None,
                "question": question.content if question else "",
                "answer": answer.content if answer else "",
                "author_name": author.name if author else None,
                "duration_s": duration,
                **usage_breakdown(db, RunUsage.run_id == run.id),
            }
        )
    return out
