"""Archive and trash of rooms, conversations and tasks.

Archive: the thing stays (visible in its Archive view, readable) but is out of the way – an archived room takes no new
runs (chat, tasks, schedules, channels, sub-room calls), archived conversations and tasks leave the default lists.
Trash: deleting moves it here (`deleted_at`); it is hidden everywhere – rooms through `Principal.hidden_rooms`, so
every permission check treats a trashed room as non-existent – and can be restored for RETENTION_DAYS, after which
`purge()` (scheduler housekeeping) deletes it for good.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Conversation, Room, Task, User
from .names import unique_name

RETENTION_DAYS = 30
MODELS: dict[str, Any] = {"rooms": Room, "conversations": Conversation, "tasks": Task}


class TrashError(ValueError):
    pass


def unavailable(room: Room | None) -> str | None:
    """Why a room takes no runs now (None = it does)."""
    if room is None or room.deleted_at is not None:
        return "The room is in the trash"
    if room.archived_at is not None:
        return "The room is archived – restore it from the archive to run it"
    return None


def trash(obj, user_id: str | None) -> None:
    if obj.deleted_at is None:
        obj.deleted_at, obj.deleted_by = datetime.now(UTC), user_id


def restore(db: Session, obj) -> list[str]:
    """Back from the trash; returns notes (e.g. a renamed room because the name was taken meanwhile)."""
    notes: list[str] = []
    if obj.deleted_at is None:
        return notes
    if isinstance(obj, Room):
        name = unique_name(db, Room.name, obj.name, Room.deleted_at.is_(None), Room.id != obj.id, limit=200)
        if name != obj.name:
            notes.append(f"Renamed to '{name}' – the name is taken")
            obj.name = name
    elif isinstance(obj, Task):
        room = db.get(Room, obj.room_id)
        if room is None or room.deleted_at is not None:
            raise TrashError("Restore the task's room first")
        if obj.status != "done":
            title = unique_name(
                db,
                Task.title,
                obj.title,
                Task.room_id == obj.room_id,
                Task.status != "done",
                Task.deleted_at.is_(None),
                Task.id != obj.id,
                limit=300,
            )
            if title != obj.title:
                notes.append(f"Renamed to '{title}' – an open task has that title")
                obj.title = title
    elif isinstance(obj, Conversation):
        room = db.get(Room, obj.room_id)
        if room is None or room.deleted_at is not None:
            raise TrashError("Restore the conversation's room first")
    obj.deleted_at, obj.deleted_by = None, None
    return notes


def archive(obj, on: bool = True) -> None:
    obj.archived_at = datetime.now(UTC) if on else None


def purge(db: Session, now: datetime | None = None, days: int = RETENTION_DAYS) -> int:
    """Deletes for good what has been in the trash longer than `days`."""
    cutoff = (now or datetime.now(UTC)) - timedelta(days=days)
    count = 0
    for model in (Task, Conversation, Room):
        for obj in db.scalars(select(model).where(model.deleted_at.is_not(None), model.deleted_at < cutoff)):
            db.delete(obj)
            count += 1
    db.commit()
    return count


def expires(obj) -> datetime | None:
    if obj.deleted_at is None:
        return None
    deleted = obj.deleted_at if obj.deleted_at.tzinfo else obj.deleted_at.replace(tzinfo=UTC)
    return deleted + timedelta(days=RETENTION_DAYS)


def item_out(db: Session, kind: str, obj, users: dict[str, str]) -> dict[str, Any]:
    room = obj if kind == "rooms" else db.get(Room, obj.room_id)
    return {
        "kind": kind,
        "id": obj.id,
        "name": obj.name if kind == "rooms" else obj.title,
        "room_id": room.id if room else None,
        "room_name": room.name if room else "",
        "deleted_at": obj.deleted_at,
        "deleted_by": obj.deleted_by,
        "deleted_by_name": users.get(obj.deleted_by or "", ""),
        "expires_at": expires(obj),
    }


def user_names(db: Session) -> dict[str, str]:
    return {u.id: u.display_name or u.username for u in db.scalars(select(User))}
