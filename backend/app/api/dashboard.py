"""The home page: what is running, waiting, overdue, failing, and what it costs – only what you may see."""

from datetime import UTC, date, datetime, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..access import Principal
from ..db import get_db
from ..engine.runner import manager, month_usage
from ..models import Conversation, Room, Run, Task, UsageRecord
from ..settings_store import effective_limits
from .auth import current, require_auth
from .guards import can_see_conversation

router = APIRouter(prefix="/api", tags=["dashboard"], dependencies=[Depends(require_auth)])


def _day_cost(db: Session, since: datetime, user_id: str | None = None) -> float:
    runs = select(func.coalesce(func.sum(Run.cost_usd), 0.0)).where(Run.started_at >= since)
    extra = select(func.coalesce(func.sum(UsageRecord.cost_usd), 0.0)).where(UsageRecord.created_at >= since)
    if user_id:
        runs, extra = runs.where(Run.user_id == user_id), extra.where(UsageRecord.user_id == user_id)
    return float(db.scalar(runs) or 0) + float(db.scalar(extra) or 0)


@router.get("/dashboard")
def dashboard(p: Principal = Depends(current), db: Session = Depends(get_db)):
    rooms = {r.id: r for r in db.scalars(select(Room)) if p.can("rooms", "view", r.id)}
    convs: dict[str, Conversation] = {}

    def visible_run(run: Run) -> bool:
        conv = convs.get(run.conversation_id) or db.get(Conversation, run.conversation_id)
        if conv is None:
            return False
        convs[conv.id] = conv
        return run.room_id in rooms and can_see_conversation(p, conv)

    def run_out(run: Run) -> dict:
        conv = convs.get(run.conversation_id)
        return {
            "id": run.id,
            "room_id": run.room_id,
            "room_name": rooms[run.room_id].name,
            "conversation_id": run.conversation_id,
            "conversation_title": conv.title if conv else "",
            "status": run.status,
            "error": (run.error or "")[:300],
            "cost_usd": run.cost_usd,
            "started_at": run.started_at,
            "finished_at": run.finished_at,
            "trigger": run.trigger,
        }

    running = []
    for run_id, ctx in list(manager.active.items()):
        run = db.get(Run, run_id)
        if run is not None and not ctx.done and visible_run(run):
            running.append({**run_out(run), "waiting": bool(ctx.pending)})

    week = datetime.now(UTC) - timedelta(days=7)
    failed = [
        run_out(r)
        for r in db.scalars(
            select(Run)
            .where(Run.status.in_(("failed", "limit_reached")), Run.started_at >= week)
            .order_by(Run.started_at.desc())
            .limit(50)
        )
        if visible_run(r)
    ][:8]

    today = date.today().isoformat()
    soon = (date.today() + timedelta(days=3)).isoformat()
    open_tasks = db.scalars(
        select(Task)
        .where(Task.status != "done", Task.room_id.in_(list(rooms) or [""]), Task.deleted_at.is_(None))
        .order_by(Task.due_date)
    ).all()

    def task_out(t: Task) -> dict:
        return {
            "id": t.id,
            "title": t.title,
            "status": t.status,
            "priority": t.priority,
            "due_date": t.due_date,
            "room_id": t.room_id,
            "room_name": rooms[t.room_id].name,
        }

    overdue = [task_out(t) for t in open_tasks if t.due_date and t.due_date < today][:10]
    due_soon = [task_out(t) for t in open_tasks if t.due_date and today <= t.due_date <= soon][:10]
    review = [task_out(t) for t in open_tasks if t.status == "review"][:10]

    recent = [
        c
        for c in db.scalars(
            select(Conversation)
            .where(
                Conversation.room_id.in_(list(rooms) or [""]),
                Conversation.user_id == p.user_id,
                Conversation.deleted_at.is_(None),
            )
            .order_by(Conversation.updated_at.desc())
            .limit(6)
        )
    ]

    midnight = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    see_all = p.can("usage", "view")
    month_cost, _ = month_usage(db, None if see_all else p.user_id)
    limits = effective_limits(db)
    return {
        "running": running,
        "failed": failed,
        "overdue": overdue,
        "due_soon": due_soon,
        "review": review,
        "recent": [
            {
                "id": c.id,
                "title": c.title,
                "room_id": c.room_id,
                "room_name": rooms[c.room_id].name,
                "updated_at": c.updated_at,
            }
            for c in recent
        ],
        "spend": {
            "scope": "app" if see_all else "me",
            "today_usd": round(_day_cost(db, midnight, None if see_all else p.user_id), 4),
            "month_usd": round(month_cost, 4),
            "month_limit_usd": limits.get("monthly_cost_usd") if see_all else None,
        },
        "counts": {
            "rooms": len(rooms),
            "open_tasks": len(open_tasks),
        },
    }
