"""Task board API. You see the tasks of rooms you can view; you create and run them in rooms you can use;
you change your own tasks (or any task of a room you edit)."""

from datetime import UTC, date, datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .. import notifications, trash
from .. import tasks as board
from ..access import Principal
from ..db import get_db
from ..engine.runner import manager
from ..models import Room, Task, TaskComment, User
from ..names import check_capacity, ensure_unique
from ..variables import fill_template, find_template
from .auth import current, require_auth

router = APIRouter(prefix="/api/tasks", tags=["tasks"], dependencies=[Depends(require_auth)])


class TaskIn(BaseModel):
    room_id: str
    title: str = Field(min_length=1, max_length=300)
    description: str = Field("", max_length=20000)
    status: str = "backlog"
    priority: str = "normal"
    labels: list[str] = Field(default_factory=list, max_length=20)
    due_date: str | None = None
    needs_review: bool = True
    # Only for administrators: the earlier due dates to keep (removing entries); None = unchanged.
    due_history: list[dict] | None = None
    # Left out = unchanged (clients that do not know them keep them as they are).
    checklist: list | None = Field(None, max_length=200)
    depends_on: list[str] | None = Field(None, max_length=50)
    # {freq: daily|weekly|monthly|yearly, interval, until}; null = does not repeat.
    recurrence: dict | None = None

    @field_validator("status")
    @classmethod
    def _status(cls, v: str) -> str:
        if v not in board.STATUSES:
            raise ValueError(f"status must be one of {', '.join(board.STATUSES)}")
        return v

    @field_validator("priority")
    @classmethod
    def _priority(cls, v: str) -> str:
        if v not in board.PRIORITIES:
            raise ValueError(f"priority must be one of {', '.join(board.PRIORITIES)}")
        return v

    @field_validator("due_date")
    @classmethod
    def _due(cls, v: str | None) -> str | None:
        if v:
            date.fromisoformat(v)
        return v or None

    @field_validator("labels")
    @classmethod
    def _labels(cls, v: list[str]) -> list[str]:
        return sorted({x.strip()[:40] for x in v if x.strip()})


# Set separately from the plain fields (validated, or only when sent).
EXTRA_FIELDS = {"due_history", "checklist", "depends_on", "recurrence"}


class TaskBatchIn(TaskIn):
    """The same task for several rooms (each gets its own copy) or for all rooms you can use."""

    room_id: str = ""
    room_ids: list[str] = Field(default_factory=list, max_length=200)
    all_rooms: bool = False


class FromTemplateIn(BaseModel):
    room_id: str
    template_id: str
    values: dict = Field(default_factory=dict)
    # Optional changes on top of the template (e.g. another due date).
    due_date: str | None = None
    priority: str | None = None
    status: str = "backlog"


class PostponeIn(BaseModel):
    due_date: str
    reason: str = Field("", max_length=500)

    @field_validator("due_date")
    @classmethod
    def _due(cls, v: str) -> str:
        date.fromisoformat(v)
        return v


class MoveIn(BaseModel):
    status: str
    # Ids of the column in their new order (the moved task included).
    order: list[str] = Field(default_factory=list, max_length=1000)


class ReviewIn(BaseModel):
    approve: bool
    feedback: str = Field("", max_length=20000)


class CommentIn(BaseModel):
    text: str = Field(min_length=1, max_length=20000)


def _users(db: Session) -> dict[str, str]:
    return {u.id: u.display_name or u.username for u in db.scalars(select(User))}


def _deps_out(db: Session, p: Principal, ids: list[str]) -> list[dict]:
    """Tasks of a dependency list as the caller may see them (others only by status)."""
    out = []
    for tid in ids:
        dep = db.get(Task, tid)
        if dep is None:
            continue
        if p.can("rooms", "view", dep.room_id):
            room = db.get(Room, dep.room_id)
            out.append(
                {
                    "id": dep.id,
                    "title": dep.title,
                    "status": dep.status,
                    "room_id": dep.room_id,
                    "room_name": room.name if room else "",
                }
            )
        else:
            out.append({"id": dep.id, "title": None, "status": dep.status, "hidden": True})
    return out


def _out(db: Session, task: Task, p: Principal | None = None) -> dict:
    room = db.get(Room, task.room_id)
    out = board.task_out(task, room.name if room else "", _users(db))
    out["blocked"] = bool(board.blockers(db, task))
    if p is not None:
        out["dependencies"] = _deps_out(db, p, task.depends_on or [])
    return out


def _apply_extras(db: Session, p: Principal, task: Task, body: "TaskIn") -> None:
    """Checklist, dependencies and recurrence – only those the request sends."""
    sent = body.model_fields_set
    try:
        if "checklist" in sent:
            task.checklist = board.check_checklist(body.checklist or [], task.checklist)
        if "recurrence" in sent:
            rec = board.check_recurrence(body.recurrence)
            old_next = (task.recurrence or {}).get("next_id")
            task.recurrence = {**rec, **({"next_id": old_next} if old_next else {})} if rec else None
        if "depends_on" in sent:
            ids = list(dict.fromkeys(body.depends_on or []))
            if len(ids) > board.MAX_DEPENDENCIES:
                raise board.TaskError(f"At most {board.MAX_DEPENDENCIES} dependencies")
            for tid in set(ids) - set(task.depends_on or []):
                dep = db.get(Task, tid)
                # Only tasks you can see may be waited for.
                if dep is None or not p.can("rooms", "view", dep.room_id):
                    raise board.TaskError(f"Task {tid} not found")
            if task.id in ids or board.creates_cycle(db, task.id, ids):
                raise board.TaskError("A task cannot wait for itself (the dependencies would form a cycle)")
            task.depends_on = ids
    except board.TaskError as exc:
        raise HTTPException(400, str(exc)) from exc


def _task(db: Session, p: Principal, task_id: str) -> Task:
    task = db.get(Task, task_id)
    if task is None or task.deleted_at is not None or not p.can("rooms", "view", task.room_id):
        raise HTTPException(404, "Task not found")
    return task


def _may_change(p: Principal, task: Task) -> None:
    if p.can("rooms", "edit", task.room_id):
        return
    if task.created_by == p.user_id and p.can("rooms", "use", task.room_id):
        return
    raise HTTPException(403, "Only the task's author or an editor of the room may change it")


@router.get("")
def list_tasks(
    room_id: str | None = None,
    status: str | None = None,
    created_by: str | None = None,
    priority: str | None = None,
    label: str | None = None,
    q: str | None = None,
    include_done: bool = True,
    archived: bool = False,
    limit: int = Query(500, ge=1, le=2000),
    p: Principal = Depends(current),
    db: Session = Depends(get_db),
):
    stmt = select(Task)
    visible = p.ids("rooms", "view")
    if visible is not None:
        stmt = stmt.where(Task.room_id.in_(visible or {""}))
    stmt = stmt.where(Task.deleted_at.is_(None), Task.room_id.not_in(p.hidden_rooms or {""}))
    stmt = stmt.where(Task.archived_at.is_not(None) if archived else Task.archived_at.is_(None))
    if room_id:  # one id or several, comma separated
        stmt = stmt.where(Task.room_id.in_([r for r in room_id.split(",") if r]))
    if status:
        stmt = stmt.where(Task.status.in_(status.split(",")))
    if not include_done:
        stmt = stmt.where(Task.status != "done")
    if created_by:  # one user id or several, comma separated
        stmt = stmt.where(Task.created_by.in_([u for u in created_by.split(",") if u]))
    if priority:
        stmt = stmt.where(Task.priority.in_(priority.split(",")))
    if q:
        like = f"%{q}%"
        stmt = stmt.where(or_(Task.title.ilike(like), Task.description.ilike(like), Task.result.ilike(like)))
    rows = db.scalars(stmt.order_by(Task.position, Task.created_at).limit(limit)).all()
    if label:
        rows = [t for t in rows if label in (t.labels or [])]
    rooms = {r.id: r.name for r in db.scalars(select(Room))}
    users = _users(db)
    dep_ids = {tid for t in rows for tid in t.depends_on or []}
    open_deps = (
        set(db.scalars(select(Task.id).where(Task.id.in_(dep_ids), Task.status != "done"))) if dep_ids else set()
    )
    out = []
    for t in rows:
        item = board.task_out(t, rooms.get(t.room_id, ""), users)
        item["blocked"] = any(tid in open_deps for tid in t.depends_on or [])
        out.append(item)
    return out


def _unique_title(db: Session, title: str, room_id: str, exclude_id: str | None = None) -> None:
    """No two open (not done) tasks of one room with the same title."""
    room = db.get(Room, room_id)
    ensure_unique(
        db,
        Task.title,
        title,
        Task.room_id == room_id,
        Task.status != "done",
        Task.deleted_at.is_(None),
        exclude_id=exclude_id,
        what=f"open task in room '{room.name if room else room_id}'",
    )


def _new_task(db: Session, p: Principal, body: TaskIn, room_id: str) -> Task:
    if db.get(Room, room_id) is None or not p.can("rooms", "view", room_id):
        raise HTTPException(404, "Room not found")
    p.require("rooms", "use", room_id)
    check_capacity(db, "max_tasks")
    _unique_title(db, body.title, room_id)
    last = db.scalars(select(Task.position).where(Task.status == body.status).order_by(Task.position.desc())).first()
    fields = body.model_dump(include=set(TaskIn.model_fields) - EXTRA_FIELDS - {"room_id"})
    task = Task(
        **fields,
        room_id=room_id,
        due_history=[],
        created_by=p.user_id,
        source="api" if p.via_token else "ui",
        position=(last or 0) + 1,
        checklist=[],
        depends_on=[],
    )
    db.add(task)
    db.flush()
    _apply_extras(db, p, task, body)
    return task


@router.post("", status_code=201)
def create_task(body: TaskIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    task = _new_task(db, p, body, body.room_id)
    db.commit()
    return _out(db, task, p)


@router.post("/from-template", status_code=201)
def create_from_template(body: FromTemplateIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """A task from a task template of the room, with the template's form filled in."""
    room = db.get(Room, body.room_id)
    if room is None or not p.can("rooms", "view", room.id):
        raise HTTPException(404, "Room not found")
    template = find_template(room, body.template_id)
    if template is None:
        raise HTTPException(404, "Task template not found")
    try:
        filled = fill_template(template, body.values)
        spec = TaskIn(
            room_id=room.id,
            title=filled["title"],
            description=filled["description"][:20000],
            status=body.status,
            priority=body.priority or filled["priority"],
            labels=filled["labels"],
            due_date=body.due_date or filled["due_date"],
            needs_review=filled["needs_review"],
        )
    except ValidationError as exc:
        raise HTTPException(400, exc.errors()[0]["msg"]) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    task = _new_task(db, p, spec, room.id)
    task.source_ref = {"template": filled["template"]}
    db.commit()
    return _out(db, task, p)


@router.post("/batch", status_code=201)
def create_tasks(body: TaskBatchIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """One task per room: for the rooms listed, or (all_rooms) for every room you can use."""
    if body.all_rooms and body.room_ids:
        raise HTTPException(400, "Choose either all rooms or a list of rooms")
    if body.all_rooms:
        ids = [r.id for r in db.scalars(select(Room).order_by(Room.name)) if p.can("rooms", "use", r.id)]
    else:
        ids = list(dict.fromkeys(body.room_ids))
    if not ids:
        raise HTTPException(400, "No room to create the task in")
    tasks = [_new_task(db, p, body, room_id) for room_id in ids]
    db.commit()
    rooms = {r.id: r.name for r in db.scalars(select(Room))}
    users = _users(db)
    return [board.task_out(t, rooms.get(t.room_id, ""), users) for t in tasks]


def _history_entry(db: Session, p: Principal, due: str, reason: str = "") -> dict:
    user = db.get(User, p.user_id)
    return {
        "due_date": due,
        "at": datetime.now(UTC).isoformat(),
        "by": p.user_id,
        "by_name": (user.display_name or user.username) if user else p.username,
        "reason": reason,
    }


def _entry_key(e: dict) -> tuple[str, str]:
    return (str(e.get("due_date") or ""), str(e.get("at") or ""))


@router.post("/{task_id}/postpone")
def postpone_task(task_id: str, body: PostponeIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """A new due date; the current one stays on record (history) for orientation."""
    task = _task(db, p, task_id)
    _may_change(p, task)
    if not task.due_date:
        raise HTTPException(400, "The task has no due date to postpone – set one first")
    if body.due_date == task.due_date:
        raise HTTPException(400, "That is the current due date")
    task.due_history = [*(task.due_history or []), _history_entry(db, p, task.due_date, body.reason.strip())]
    task.due_date = body.due_date
    db.commit()
    return _out(db, task, p)


@router.get("/{task_id}")
def get_task(task_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    task = _task(db, p, task_id)
    comments = db.scalars(
        select(TaskComment).where(TaskComment.task_id == task_id).order_by(TaskComment.created_at)
    ).all()
    out = _out(db, task, p)
    out["comments"] = [
        {
            "id": c.id,
            "kind": c.kind,
            "author": c.author,
            "user_id": c.user_id,
            "text": c.text,
            "created_at": c.created_at,
        }
        for c in comments
    ]
    out["can_change"] = p.can("rooms", "edit", task.room_id) or (
        task.created_by == p.user_id and p.can("rooms", "use", task.room_id)
    )
    out["can_run"] = p.can("rooms", "use", task.room_id)
    out["can_remove_due_history"] = p.is_admin
    # Open tasks that wait for this one.
    waiting = db.scalars(select(Task).where(Task.status != "done", Task.id != task.id, Task.deleted_at.is_(None))).all()
    out["dependents"] = _deps_out(db, p, [t.id for t in waiting if task.id in (t.depends_on or [])])
    return out


@router.put("/{task_id}")
def update_task(task_id: str, body: TaskIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    task = _task(db, p, task_id)
    _may_change(p, task)
    if body.room_id != task.room_id:
        p.require("rooms", "use", body.room_id)
        if task.status == "in_progress":
            raise HTTPException(409, "A task in progress cannot move to another room")
        task.conversation_id = None  # the conversation belongs to the old room
    if body.status != "done" and (body.title.strip() != task.title.strip() or body.room_id != task.room_id):
        _unique_title(db, body.title, body.room_id, exclude_id=task.id)
    history = list(task.due_history or [])
    if body.due_history is not None and [_entry_key(e) for e in body.due_history] != [_entry_key(e) for e in history]:
        if not p.is_admin:
            raise HTTPException(403, "Only administrators may remove earlier due dates")
        keep = {_entry_key(e) for e in body.due_history}
        if not keep <= {_entry_key(e) for e in history}:
            raise HTTPException(400, "Earlier due dates can only be removed, not added")
        history = [e for e in history if _entry_key(e) in keep]
    if body.due_date != task.due_date and task.due_date:
        history.append(_history_entry(db, p, task.due_date))  # every change of the date stays on record
    for key, value in body.model_dump(exclude=EXTRA_FIELDS).items():
        setattr(task, key, value)
    task.due_history = history
    _apply_extras(db, p, task, body)
    db.commit()
    return _out(db, task, p)


@router.post("/{task_id}/move")
def move_task(task_id: str, body: MoveIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """Drag and drop: the new column and the column's order."""
    if body.status not in board.STATUSES:
        raise HTTPException(400, "Unknown status")
    task = _task(db, p, task_id)
    _may_change(p, task)
    if task.status == "in_progress" and body.status != "in_progress":
        from ..engine.runner import manager

        if task.run_id in manager.active:
            raise HTTPException(409, "The team is working on it – stop the run first")
    task.status = body.status
    for i, tid in enumerate(body.order):
        other = db.get(Task, tid)
        if other is not None and p.can("rooms", "view", other.room_id) and other.status == body.status:
            other.position = float(i)
    db.commit()
    return _out(db, task, p)


class CheckIn(BaseModel):
    done: bool


@router.post("/{task_id}/checklist/{item_id}")
def check_item(
    task_id: str, item_id: str, body: CheckIn, p: Principal = Depends(current), db: Session = Depends(get_db)
):
    """Ticks (or unticks) a checklist item – whoever may run the room's tasks may do that."""
    task = _task(db, p, task_id)
    p.require("rooms", "use", task.room_id)
    items = [dict(i) for i in task.checklist or []]
    item = next((i for i in items if i.get("id") == item_id), None)
    if item is None:
        raise HTTPException(404, "Checklist item not found")
    item["done"] = body.done
    item["by"] = p.user_id if body.done else None
    item["at"] = datetime.now(UTC).isoformat() if body.done else None
    task.checklist = items
    db.commit()
    return _out(db, task, p)


@router.delete("/{task_id}", status_code=204)
def delete_task(task_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    task = _task(db, p, task_id)
    _may_change(p, task)
    if task.status == "in_progress" and task.run_id in manager.active:
        raise HTTPException(409, "The team is working on it – stop the run first")
    trash.trash(task, p.user_id)  # restorable for 30 days
    db.commit()


@router.post("/{task_id}/start", status_code=202)
async def start_task(task_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    task = _task(db, p, task_id)
    p.require("rooms", "use", task.room_id)
    if task.status == "done":
        raise HTTPException(400, "The task is done")
    try:
        run_id = await board.start(task_id, p.user_id)
    except board.TaskError as exc:
        raise HTTPException(400, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"run_id": run_id}


@router.post("/{task_id}/review")
async def review_task(task_id: str, body: ReviewIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    task = _task(db, p, task_id)
    p.require("rooms", "use", task.room_id)
    if not (p.can("rooms", "edit", task.room_id) or p.user_id in (task.created_by, task.worked_by)):
        raise HTTPException(403, "Only the task's author, whoever ran it or an editor of the room may review it")
    try:
        board.review(db, task, db.get(User, p.user_id), body.approve, body.feedback)
    except board.TaskError as exc:
        raise HTTPException(400, str(exc)) from exc
    db.commit()
    if body.approve:
        notifications.task_event(task, "task_done", p.user_id)
    run_id = None
    if not body.approve:
        try:
            run_id = await board.start(task_id, p.user_id, feedback=body.feedback)
        except RuntimeError:
            task = db.get(Task, task_id)
            db.refresh(task)
            task.status = "backlog"  # the room is busy: back in the queue with the feedback as a note
            db.commit()
        except (board.TaskError, PermissionError) as exc:
            raise HTTPException(400, str(exc)) from exc
    db.expire_all()
    return {**_out(db, db.get(Task, task_id), p), "run_id": run_id}


@router.post("/{task_id}/comments", status_code=201)
def comment(task_id: str, body: CommentIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    task = _task(db, p, task_id)
    p.require("rooms", "use", task.room_id)
    c = board.add_comment(db, task, body.text, kind="user", user=db.get(User, p.user_id))
    db.commit()
    notifications.task_event(task, "task_comment", p.user_id, body.text)
    return _comment_out(c)


def _comment_out(c: TaskComment) -> dict:
    return {
        "id": c.id,
        "kind": c.kind,
        "author": c.author,
        "user_id": c.user_id,
        "text": c.text,
        "created_at": c.created_at,
    }
