"""Names that must not repeat (rooms, floors, agents in a room, open tasks of a room, …).

Compared case- and diacritics-insensitively and without surrounding spaces ("Prodej" = " prodej " =
"Prodéj"), using the SQLite function fold() registered in db.py.
"""

from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .db import fold


def taken(db: Session, column, name: str, *where: Any, exclude_id: str | int | None = None) -> bool:
    """Whether `name` is already used in `column` (optionally among rows matching `where`)."""
    model = column.class_
    stmt = select(model.id).where(func.fold(func.trim(column)) == fold(name.strip()), *where)
    if exclude_id is not None:
        stmt = stmt.where(model.id != exclude_id)
    return db.scalar(stmt.limit(1)) is not None


def ensure_unique(
    db: Session, column, name: str, *where: Any, exclude_id: str | int | None = None, what: str = "item"
) -> None:
    if taken(db, column, name, *where, exclude_id=exclude_id):
        raise HTTPException(409, f"A {what} named '{name.strip()}' already exists – choose another name")


def unique_name(db: Session, column, name: str, *where: Any, limit: int | None = None) -> str:
    """`name`, or "name (2)", "name (3)", … – for copies, imports and templates that must not fail."""
    base = name.strip() or "?"
    candidate, n = base, 1
    while taken(db, column, candidate, *where):
        n += 1
        suffix = f" ({n})"
        candidate = (base[: limit - len(suffix)] if limit else base) + suffix
    return candidate


def check_room_capacity(db: Session) -> None:
    """The alpha administrator may cap the number of rooms of a building."""
    from .buildings import current
    from .models import Room

    cap = (current().limits or {}).get("max_rooms")
    count = db.scalar(select(func.count(Room.id)).where(Room.deleted_at.is_(None))) or 0
    if cap is not None and count >= cap:
        raise HTTPException(400, f"This building may have at most {int(cap)} rooms (set in the alpha area)")


# Other caps a building may have (practice buildings use them): limit key -> (model, what).
CAPACITY = {
    "max_agents": ("Agent", "agents"),
    "max_tasks": ("Task", "tasks"),
    "max_kbs": ("KnowledgeBase", "knowledge bases"),
    "max_kb_docs": ("KBDocument", "documents"),
    "max_schedules": ("Schedule", "schedules"),
}


def check_capacity(db: Session, key: str) -> None:
    """Raises 400 when the building already holds as many items as its limit `key` allows."""
    from . import models
    from .buildings import current

    cap = (current().limits or {}).get(key)
    if cap is None:
        return
    model_name, what = CAPACITY[key]
    model = getattr(models, model_name)
    stmt = select(func.count()).select_from(model)
    if hasattr(model, "deleted_at"):
        stmt = stmt.where(model.deleted_at.is_(None))
    if (db.scalar(stmt) or 0) >= cap:
        raise HTTPException(400, f"This building may have at most {int(cap)} {what}")
