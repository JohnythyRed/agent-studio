"""Task board: cards (Task) of rooms that the room's team works on.

Flow: backlog → in_progress (a run of the room works on it, in the task's own conversation)
→ review (you approve it, or return it with feedback and it runs again) → done.
A room can pick up its backlog by itself (room.config.tasks.auto_start): the scheduler loop starts
the most urgent task whenever the room is free. A run acts as the user who started the task, so
their permissions and limits apply.
"""

import calendar
import logging
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import event, func, inspect, select
from sqlalchemy.orm import Session

from .access import principal_for
from .db import SessionLocal
from .models import Conversation, Message, Room, Run, Task, TaskComment, User, new_id
from .settings_store import get_setting
from .trash import unavailable
from .variables import render, room_variables

log = logging.getLogger(__name__)

STATUSES = ("backlog", "in_progress", "review", "done")
PRIORITIES = ("low", "normal", "high", "urgent")
PRIORITY_ORDER = {"urgent": 0, "high": 1, "normal": 2, "low": 3}
MAX_RESULT_CHARS = 50_000
FREQS = ("daily", "weekly", "monthly", "yearly")
MAX_CHECKLIST = 100
MAX_DEPENDENCIES = 20
# How much of a finished dependency's result the next task's run sees.
DEP_RESULT_CHARS = 4000


class TaskError(ValueError):
    pass


# --- checklist, dependencies, recurrence --------------------------------------------------------------------


def check_checklist(raw: Any, old: list[dict] | None = None) -> list[dict]:
    """Validated checklist items; items keep their id (and who ticked them) across edits."""
    if not isinstance(raw, list):
        raise TaskError("The checklist must be a list")
    if len(raw) > MAX_CHECKLIST:
        raise TaskError(f"At most {MAX_CHECKLIST} checklist items")
    known = {i.get("id"): i for i in old or [] if isinstance(i, dict)}
    out = []
    for item in raw:
        if isinstance(item, str):
            item = {"text": item}
        if not isinstance(item, dict):
            raise TaskError("Invalid checklist item")
        text = str(item.get("text") or "").strip()[:500]
        if not text:
            continue
        iid = str(item.get("id") or "") or uuid.uuid4().hex[:10]
        done = bool(item.get("done"))
        prev = known.get(iid) or {}
        entry = {"id": iid, "text": text, "done": done, "by": None, "at": None}
        if done:
            entry["by"] = prev.get("by") if prev.get("done") else item.get("by")
            entry["at"] = prev.get("at") if prev.get("done") else item.get("at")
        out.append(entry)
    if len({i["id"] for i in out}) != len(out):
        raise TaskError("Checklist items must have different ids")
    return out


def check_recurrence(raw: Any) -> dict | None:
    if not raw:
        return None
    if not isinstance(raw, dict):
        raise TaskError("Invalid recurrence")
    freq = raw.get("freq")
    if freq not in FREQS:
        raise TaskError(f"Recurrence must be one of {', '.join(FREQS)}")
    try:
        interval = int(raw.get("interval") or 1)
    except (TypeError, ValueError):
        raise TaskError("The recurrence interval must be a number") from None
    if not 1 <= interval <= 365:
        raise TaskError("The recurrence interval must be 1–365")
    until = raw.get("until") or None
    if until:
        try:
            date.fromisoformat(until)
        except (TypeError, ValueError):
            raise TaskError("'until' must be a date (YYYY-MM-DD)") from None
    out = {"freq": freq, "interval": interval, "until": until}
    if raw.get("next_id"):
        out["next_id"] = raw["next_id"]
    return out


def _add_months(d: date, months: int) -> date:
    month = d.month - 1 + months
    year, month = d.year + month // 12, month % 12 + 1
    return date(year, month, min(d.day, calendar.monthrange(year, month)[1]))


def _step(rec: dict, d: date) -> date:
    n = rec.get("interval") or 1
    return {
        "daily": lambda: d + timedelta(days=n),
        "weekly": lambda: d + timedelta(weeks=n),
        "monthly": lambda: _add_months(d, n),
        "yearly": lambda: _add_months(d, 12 * n),
    }[rec["freq"]]()


def next_due(rec: dict, due: date | None, today: date) -> date:
    """The next occurrence after `due` (or after today without a due date), never in the past."""
    nxt = _step(rec, due or today)
    while nxt < today:
        nxt = _step(rec, nxt)
    return nxt


def blockers(db, task: Task) -> list[Task]:
    """Dependencies that are not done yet (deleted ones no longer block)."""
    out = []
    for tid in task.depends_on or []:
        dep = db.get(Task, tid)
        if dep is not None and dep.status != "done" and dep.deleted_at is None:
            out.append(dep)
    return out


def creates_cycle(db, task_id: str | None, deps: list[str]) -> bool:
    """Whether `task_id` would (indirectly) depend on itself."""
    if not task_id:
        return False
    stack, seen = list(deps), set()
    while stack:
        tid = stack.pop()
        if tid == task_id:
            return True
        if tid in seen:
            continue
        seen.add(tid)
        dep = db.get(Task, tid)
        if dep is not None:
            stack.extend(dep.depends_on or [])
    return False


def _spawn_next(session: Session, task: Task) -> None:
    """A recurring task was done: the next occurrence goes to the backlog (once per occurrence)."""
    rec = task.recurrence or {}
    if not rec.get("freq") or rec.get("next_id"):
        return
    today = datetime.now(UTC).date()
    due = next_due(rec, date.fromisoformat(task.due_date) if task.due_date else None, today)
    if rec.get("until") and due > date.fromisoformat(rec["until"]):
        return
    last = session.scalar(select(func.max(Task.position)).where(Task.status == "backlog"))
    series = task.series_id or task.id
    nxt = Task(
        id=new_id(),
        room_id=task.room_id,
        title=task.title,
        description=task.description,
        priority=task.priority,
        labels=list(task.labels or []),
        due_date=due.isoformat(),
        due_history=[],
        needs_review=task.needs_review,
        created_by=task.created_by,
        source=task.source,
        source_ref={k: v for k, v in (task.source_ref or {}).items() if k == "template"},
        checklist=[{**i, "done": False, "by": None, "at": None} for i in task.checklist or []],
        depends_on=[],
        recurrence={k: rec.get(k) for k in ("freq", "interval", "until")},
        series_id=series,
        position=(last or 0) + 1,
        status="backlog",
    )
    session.add(nxt)
    note = f"Repeats the task {task.id} (series {series})."
    session.add(TaskComment(task_id=nxt.id, kind="system", author="system", text=note))
    task.series_id = series
    task.recurrence = {**rec, "next_id": nxt.id}


@event.listens_for(Session, "before_flush")
def _task_done(session: Session, _ctx, _instances) -> None:
    """However a task gets done (board, review, run, chat), it gets its done time and its next occurrence."""
    changed = [o for o in session.dirty if isinstance(o, Task)]
    if not changed:
        return
    with session.no_autoflush:
        for task in changed:
            hist = inspect(task).attrs.status.history
            if not hist.added or hist.added[0] != "done" or (hist.deleted and hist.deleted[0] == "done"):
                continue
            if task.done_at is None:
                task.done_at = datetime.now(UTC)
            _spawn_next(session, task)


def prompt_for(
    task: Task, comments: list[TaskComment], feedback: str | None = None, deps: list[Task] | None = None
) -> str:
    parts = [f"<task>\n# {task.title}\n\n{task.description.strip()}\n</task>"]
    if task.checklist:
        parts.append(
            "Checklist (cover every item):\n"
            + "\n".join(f"- [{'x' if i.get('done') else ' '}] {i['text']}" for i in task.checklist)
        )
    for dep in deps or []:
        if dep.result.strip():
            result = dep.result.strip()
            if len(result) > DEP_RESULT_CHARS:
                result = result[:DEP_RESULT_CHARS] + "…"
            parts.append(f'<previous_task title="{dep.title}">\n{result}\n</previous_task>')
    meta = []
    if task.due_date:
        meta.append(f"Due: {task.due_date}")
    if task.priority != "normal":
        meta.append(f"Priority: {task.priority}")
    if task.labels:
        meta.append("Labels: " + ", ".join(task.labels))
    if meta:
        parts.append("\n".join(meta))
    notes = [c for c in comments if c.kind == "user"]
    if notes:
        parts.append("Notes on the task:\n" + "\n".join(f"- {c.author}: {c.text}" for c in notes[-10:]))
    if feedback:
        parts.append(f"<feedback>\nThe result was returned for changes:\n{feedback}\n</feedback>")
    parts.append("Work on this task and finish with the result (what was done, outputs, open points).")
    return "\n\n".join(parts)


def add_comment(db, task: Task, text: str, kind: str = "system", user: User | None = None) -> TaskComment:
    c = TaskComment(
        task_id=task.id,
        user_id=user.id if user else None,
        kind=kind,
        author=(user.display_name or user.username) if user else ("agent" if kind == "agent" else "system"),
        text=text,
    )
    db.add(c)
    return c


async def start(task_id: str, user_id: str, feedback: str | None = None) -> str:
    """Starts (or restarts with feedback) the run for a task; returns the run id.

    Raises TaskError (not startable), PermissionError (the user may not run the room), RuntimeError (room busy).
    """
    from .engine.runner import manager

    with SessionLocal() as db:
        task = db.get(Task, task_id)
        if task is None:
            raise TaskError("Task not found")
        if task.status == "in_progress" and task.run_id and task.run_id in manager.active:
            raise TaskError("The task is already being worked on")
        user = db.get(User, user_id)
        if user is None or not user.active or not principal_for(user).can("rooms", "use", task.room_id):
            raise PermissionError("You may not run this room")
        if task.deleted_at is not None:
            raise TaskError("Task not found")
        if why := unavailable(db.get(Room, task.room_id)):
            raise TaskError(why)
        waiting = blockers(db, task)
        if waiting:
            raise TaskError("Waiting for: " + ", ".join(f"'{t.title}'" for t in waiting))
        if any(ctx.room_id == task.room_id and not ctx.done for ctx in manager.active.values()):
            raise RuntimeError("The room is busy – the task will wait")
        conv = db.get(Conversation, task.conversation_id) if task.conversation_id else None
        # A returned task continues in its conversation (the team sees its first try); others start fresh.
        continuing = conv is not None and conv.user_id == user.id and bool(task.run_id)
        if not continuing:
            conv = Conversation(room_id=task.room_id, title=f"📋 {task.title}"[:80], user_id=user.id)
            db.add(conv)
            db.flush()
            task.conversation_id = conv.id
        comments = db.scalars(select(TaskComment).where(TaskComment.task_id == task.id)).all()
        if feedback and continuing:
            text = f"<feedback>\n{feedback}\n</feedback>\n\nRework the task accordingly and give the full new result."
        else:
            deps = [d for d in (db.get(Task, tid) for tid in task.depends_on or []) if d is not None]
            text = prompt_for(task, comments, feedback, deps)
        # The task's {{variables}} take the room's current values.
        lang = get_setting(db, "language") or "cs"
        text = render(text, room_variables(db, db.get(Room, task.room_id), lang=lang))
        task.status, task.worked_by = "in_progress", user.id
        task.started_at = task.started_at or datetime.now(UTC)
        db.commit()
        conv_id, title = conv.id, task.title
    try:
        run_id = await manager.start(
            conv_id, text, trigger={"kind": "task", "name": title, "task_id": task_id}, user_id=user_id
        )
    except Exception:
        with SessionLocal() as db:
            task = db.get(Task, task_id)
            if task is not None and task.status == "in_progress":
                task.status = "backlog"
                db.commit()
        raise
    with SessionLocal() as db:
        task = db.get(Task, task_id)
        task.run_id = run_id
        db.commit()
    return run_id


async def run_finished(run_id: str) -> None:
    """Moves the task of a finished run: to review/done with its result, or back to the backlog."""
    with SessionLocal() as db:
        run = db.get(Run, run_id)
        trigger = (run.trigger or {}) if run else {}
        if run is None or trigger.get("kind") != "task":
            return
        task = db.get(Task, trigger.get("task_id"))
        if task is None or task.run_id != run_id:
            return
        answer = db.scalar(select(Message.content).where(Message.run_id == run_id, Message.role == "assistant"))
        if run.status == "completed":
            task.result = (answer or "")[:MAX_RESULT_CHARS]
            task.status = "review" if task.needs_review else "done"
            if task.status == "done":
                task.done_at = datetime.now(UTC)
            add_comment(db, task, f"Run finished ({run.status}).")
        else:
            task.status = "backlog"
            add_comment(db, task, f"Run ended with {run.status}: {run.error or ''}".strip())
        db.commit()
        info = {"task_id": task.id, "status": task.status, "run_id": run_id}
        if task.status in ("review", "done"):
            from . import notifications

            notifications.task_event(task, "task_review" if task.status == "review" else "task_done")
    for listener in listeners:
        try:
            await listener("task_updated", info)
        except Exception:
            log.exception("Task listener failed")


# Other modules (chat channels) follow task changes.
listeners: list = []


def review(db, task: Task, user: User, approve: bool, feedback: str = "") -> None:
    if task.status != "review":
        raise TaskError("The task is not waiting for review")
    if approve:
        task.status, task.done_at = "done", datetime.now(UTC)
        add_comment(db, task, feedback or "Approved.", kind="user", user=user)
    else:
        if not feedback.strip():
            raise TaskError("Say what should change")
        add_comment(db, task, feedback, kind="user", user=user)


async def pick_up(now: datetime | None = None) -> list[str]:
    """Scheduler loop: rooms with auto_start take their most urgent backlog task when free."""
    from .engine.runner import manager

    started = []
    with SessionLocal() as db:
        rooms = [r for r in db.scalars(select(Room)) if ((r.config or {}).get("tasks") or {}).get("auto_start")]
        candidates = []
        for room in rooms:
            if any(ctx.room_id == room.id and not ctx.done for ctx in manager.active.values()):
                continue
            if room.deleted_at is not None or room.archived_at is not None:
                continue
            tasks = db.scalars(
                select(Task).where(
                    Task.room_id == room.id,
                    Task.status == "backlog",
                    Task.deleted_at.is_(None),
                    Task.archived_at.is_(None),
                )
            ).all()
            tasks = [t for t in tasks if t.created_by and not blockers(db, t)]
            if tasks:
                best = min(tasks, key=lambda t: (PRIORITY_ORDER.get(t.priority, 2), t.due_date or "9999", t.position))
                candidates.append((best.id, best.worked_by or best.created_by))
    for task_id, user_id in candidates:
        try:
            started.append(await start(task_id, user_id))
        except (TaskError, PermissionError, RuntimeError) as exc:
            log.info("Auto start of task %s skipped: %s", task_id, exc)
    return started


def task_out(task: Task, room_name: str = "", users: dict[str, str] | None = None) -> dict[str, Any]:
    users = users or {}
    return {
        "id": task.id,
        "room_id": task.room_id,
        "room_name": room_name,
        "title": task.title,
        "description": task.description,
        "status": task.status,
        "priority": task.priority,
        "labels": task.labels or [],
        "due_date": task.due_date,
        "due_history": task.due_history or [],
        "position": task.position,
        "needs_review": task.needs_review,
        "created_by": task.created_by,
        "created_by_name": users.get(task.created_by or "", ""),
        "worked_by": task.worked_by,
        "source": task.source,
        "template": (task.source_ref or {}).get("template"),
        "conversation_id": task.conversation_id,
        "run_id": task.run_id,
        "result": task.result,
        "created_at": task.created_at,
        "updated_at": task.updated_at,
        "started_at": task.started_at,
        "done_at": task.done_at,
        "checklist": task.checklist or [],
        "depends_on": task.depends_on or [],
        "recurrence": task.recurrence,
        "series_id": task.series_id,
    }
