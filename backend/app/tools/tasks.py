"""Task board tools: an agent can plan work as tasks of its room and look at the board."""

import asyncio
from typing import Any

from sqlalchemy import select

from ..db import SessionLocal
from ..models import Task, TaskComment
from ..names import taken
from ..plugins import register_tool
from ..tasks import MAX_DEPENDENCIES, PRIORITIES, STATUSES
from .base import Tool, ToolContext, ToolError


def _add(room_id: str, user_id: str | None, args: dict[str, Any]) -> str:
    title = str(args.get("title") or "").strip()[:300]
    if not title:
        raise ToolError("A task needs a title")
    priority = args.get("priority") or "normal"
    if priority not in PRIORITIES:
        raise ToolError(f"priority must be one of {', '.join(PRIORITIES)}")
    deps = list(dict.fromkeys(str(d) for d in args.get("depends_on") or []))
    if len(deps) > MAX_DEPENDENCIES:
        raise ToolError(f"At most {MAX_DEPENDENCIES} dependencies")
    with SessionLocal() as db:
        if taken(db, Task.title, title, Task.room_id == room_id, Task.status != "done"):
            raise ToolError(f"An open task named '{title}' already exists in this room – use another title")
        for tid in deps:
            dep = db.get(Task, tid)
            if dep is None or dep.room_id != room_id or dep.deleted_at is not None:
                raise ToolError(f"Task {tid} not found in this room (use ids returned by task_create or task_list)")
        task = Task(
            depends_on=deps,
            labels=_labels(args.get("labels")),
            room_id=room_id,
            title=title,
            description=str(args.get("description") or "")[:20000],
            priority=priority,
            created_by=user_id,
            source="agent",
            position=float(db.query(Task).count() + 1),
        )
        db.add(task)
        db.commit()
        waits = f", waits for {', '.join(deps)}" if deps else ""
        return f"Task created (id {task.id}{waits}): {title}"


def _labels(raw: Any) -> list[str]:
    return list(dict.fromkeys(str(x).strip()[:40] for x in raw or [] if str(x).strip()))[:10]


def _own(db, room_id: str, task_id: str) -> Task:
    task = db.get(Task, str(task_id or ""))
    if task is None or task.room_id != room_id or task.deleted_at is not None:
        raise ToolError(f"Task {task_id} not found in this room")
    return task


def _get(room_id: str, task_id: str) -> str:
    with SessionLocal() as db:
        t = _own(db, room_id, task_id)
        comments = db.scalars(
            select(TaskComment).where(TaskComment.task_id == t.id).order_by(TaskComment.created_at)
        ).all()
        lines = [
            f"# {t.title} (id {t.id})",
            f"status: {t.status} · priority: {t.priority} · labels: {', '.join(t.labels or []) or '-'}",
            f"waits for: {', '.join(t.depends_on or []) or '-'}",
            "",
            t.description or "(no description)",
        ]
        if t.result:
            lines += ["", "## Result", t.result]
        if comments:
            lines += ["", "## Comments"] + [f"- {c.author or c.kind}: {c.text}" for c in comments[-30:]]
        return "\n".join(lines)


def _update(room_id: str, agent_name: str, args: dict[str, Any]) -> str:
    with SessionLocal() as db:
        t = _own(db, room_id, args.get("id"))
        changed = []
        if args.get("labels") is not None:
            t.labels = _labels(args["labels"])
            changed.append("labels")
        if args.get("priority"):
            if args["priority"] not in PRIORITIES:
                raise ToolError(f"priority must be one of {', '.join(PRIORITIES)}")
            t.priority = args["priority"]
            changed.append("priority")
        if str(args.get("comment") or "").strip():
            db.add(TaskComment(task_id=t.id, kind="agent", author=agent_name, text=str(args["comment"])[:20000]))
            changed.append("comment")
        if not changed:
            raise ToolError("Nothing to change: give labels, priority or comment")
        db.commit()
        return f"Task {t.id} updated ({', '.join(changed)})."


def _list(room_id: str, status: str | None) -> str:
    with SessionLocal() as db:
        stmt = select(Task).where(Task.room_id == room_id, Task.deleted_at.is_(None))
        if status:
            stmt = stmt.where(Task.status == status)
        rows = db.scalars(stmt.order_by(Task.status, Task.position).limit(100)).all()
    if not rows:
        return "No tasks."
    return "\n".join(
        f"- [{t.status}] {t.title} (id {t.id}, priority {t.priority}"
        f"{', labels ' + ', '.join(t.labels) if t.labels else ''}{', due ' + t.due_date if t.due_date else ''})"
        for t in rows
    )


@register_tool
class TaskCreate(Tool):
    name = "task_create"
    description = (
        "Add a task to this room's task board (backlog), e.g. to split big work into steps for later. "
        "The task is worked on later as its own run; give it a clear title and a self-contained description."
    )
    label = {"cs": "Úkoly: přidat úkol", "en": "Tasks: add a task"}
    parameters = {
        "type": "object",
        "properties": {
            "title": {"type": "string"},
            "description": {"type": "string"},
            "priority": {"type": "string", "enum": list(PRIORITIES)},
            "labels": {"type": "array", "items": {"type": "string"}, "description": "Short labels, e.g. bug"},
            "depends_on": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Ids of tasks of this room that must be done before this one can start",
            },
        },
        "required": ["title"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        return await asyncio.to_thread(_add, ctx.room_id, ctx.user_id, args)


@register_tool
class TaskList(Tool):
    name = "task_list"
    description = "List the tasks on this room's task board (optionally of one status)."
    label = {"cs": "Úkoly: přehled", "en": "Tasks: list"}
    parameters = {
        "type": "object",
        "properties": {"status": {"type": "string", "enum": list(STATUSES)}},
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        return await asyncio.to_thread(_list, ctx.room_id, args.get("status"))


@register_tool
class TaskGet(Tool):
    name = "task_get"
    description = "Read one task of this room's board in full: description, labels, dependencies, result, comments."
    label = {"cs": "Úkoly: detail úkolu", "en": "Tasks: read a task"}
    parameters = {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]}

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        return await asyncio.to_thread(_get, ctx.room_id, args.get("id"))


@register_tool
class TaskUpdate(Tool):
    name = "task_update"
    description = (
        "Change a task of this room's board: replace its labels (e.g. triage states like needs-info), set its "
        "priority, or add a comment. The status follows the board (people move tasks, runs finish them)."
    )
    label = {"cs": "Úkoly: upravit úkol", "en": "Tasks: update a task"}
    parameters = {
        "type": "object",
        "properties": {
            "id": {"type": "string"},
            "labels": {"type": "array", "items": {"type": "string"}},
            "priority": {"type": "string", "enum": list(PRIORITIES)},
            "comment": {"type": "string"},
        },
        "required": ["id"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        return await asyncio.to_thread(_update, ctx.room_id, ctx.agent_name, args)
