"""Trash (restore within 30 days, delete for good), archive and bulk actions for rooms, conversations and tasks."""

from dataclasses import replace
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import tasks as board
from .. import trash
from ..access import Principal
from ..db import get_db
from ..engine.runner import manager
from ..models import Floor, Room
from .auth import current, require_auth
from .guards import can_see_conversation

router = APIRouter(prefix="/api", tags=["trash"], dependencies=[Depends(require_auth)])

Kind = Literal["rooms", "conversations", "tasks"]


class ItemRef(BaseModel):
    kind: Kind
    id: str


class ItemsIn(BaseModel):
    items: list[ItemRef] = Field(min_length=1, max_length=500)


class BulkIn(BaseModel):
    kind: Kind
    ids: list[str] = Field(min_length=1, max_length=500)
    # archive | unarchive | trash | move (tasks: status) | floor (rooms: floor_id)
    action: Literal["archive", "unarchive", "trash", "move", "floor"]
    status: str | None = None
    floor_id: str | None = None


def _unhidden(p: Principal) -> Principal:
    """The caller's rights as if nothing were in the trash (to manage the trash itself)."""
    return replace(p, hidden_rooms=frozenset())


def _may_manage(db: Session, p: Principal, kind: str, obj) -> bool:
    """Who may archive, trash, restore or delete it: room editors; your own conversations and tasks."""
    if kind == "rooms":
        return p.can("rooms", "edit", obj.id)
    if p.can("rooms", "edit", obj.room_id):
        return True
    if kind == "conversations":
        return obj.user_id == p.user_id and p.can("rooms", "use", obj.room_id)
    return obj.created_by == p.user_id and p.can("rooms", "use", obj.room_id)


def _busy(kind: str, obj) -> bool:
    active = [ctx for ctx in manager.active.values() if not ctx.done]
    if kind == "rooms":
        return any(ctx.room_id == obj.id for ctx in active)
    if kind == "conversations":
        return any(getattr(ctx, "conversation_id", None) == obj.id for ctx in active)
    return obj.status == "in_progress" and obj.run_id in manager.active


@router.get("/trash")
def list_trash(p: Principal = Depends(current), db: Session = Depends(get_db)):
    q = _unhidden(p)
    users = trash.user_names(db)
    out = []
    for kind, model in trash.MODELS.items():
        for obj in db.scalars(select(model).where(model.deleted_at.is_not(None)).order_by(model.deleted_at.desc())):
            if kind != "rooms":
                room = db.get(Room, obj.room_id)
                if room is None or room.deleted_at is not None:
                    continue  # comes back with its room
            if _may_manage(db, q, kind, obj):
                out.append(trash.item_out(db, kind, obj, users))
    out.sort(key=lambda x: x["deleted_at"], reverse=True)
    return {"items": out, "retention_days": trash.RETENTION_DAYS}


def _trashed(db: Session, p: Principal, ref: ItemRef):
    obj = db.get(trash.MODELS[ref.kind], ref.id)
    if obj is None or obj.deleted_at is None or not _may_manage(db, _unhidden(p), ref.kind, obj):
        raise HTTPException(404, "Not in the trash")
    return obj


@router.post("/trash/restore")
def restore_items(body: ItemsIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    done, failed, notes = [], [], []
    for ref in body.items:
        try:
            obj = _trashed(db, p, ref)
            notes += trash.restore(db, obj)
            db.flush()
            done.append(ref.id)
        except (HTTPException, trash.TrashError) as exc:
            failed.append({"id": ref.id, "error": getattr(exc, "detail", None) or str(exc)})
    db.commit()
    return {"done": done, "failed": failed, "notes": notes}


@router.post("/trash/delete")
def delete_items(body: ItemsIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """Deletes for good (no way back)."""
    done, failed = [], []
    for ref in body.items:
        try:
            db.delete(_trashed(db, p, ref))
            db.flush()
            done.append(ref.id)
        except HTTPException as exc:
            failed.append({"id": ref.id, "error": exc.detail})
    db.commit()
    return {"done": done, "failed": failed}


@router.post("/bulk")
def bulk(body: BulkIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """One action on many rooms, conversations or tasks; each item is checked on its own."""
    model = trash.MODELS[body.kind]
    if body.action == "move" and (body.kind != "tasks" or body.status not in board.STATUSES):
        raise HTTPException(400, "move needs tasks and a status")
    if body.action == "floor":
        if body.kind != "rooms":
            raise HTTPException(400, "floor is for rooms")
        if body.floor_id is not None and db.get(Floor, body.floor_id) is None:
            raise HTTPException(400, "Floor not found")
    done, failed = [], []
    for item_id in dict.fromkeys(body.ids):
        obj = db.get(model, item_id)
        visible = (
            obj is not None
            and obj.deleted_at is None
            and (p.can("rooms", "view", obj.id if body.kind == "rooms" else obj.room_id))
        )
        if visible and body.kind == "conversations":
            visible = can_see_conversation(p, obj)
        if not visible:
            failed.append({"id": item_id, "error": "Not found"})
            continue
        if not _may_manage(db, p, body.kind, obj):
            failed.append({"id": item_id, "error": "Not allowed"})
            continue
        if body.action in ("trash", "move", "archive") and _busy(body.kind, obj):
            failed.append({"id": item_id, "error": "Working right now – stop the run first"})
            continue
        if body.action == "archive":
            trash.archive(obj, True)
        elif body.action == "unarchive":
            trash.archive(obj, False)
        elif body.action == "trash":
            trash.trash(obj, p.user_id)
        elif body.action == "move":
            obj.status = body.status
        elif body.action == "floor":
            obj.floor_id = body.floor_id
        done.append(item_id)
    db.commit()
    return {"done": done, "failed": failed}


@router.get("/archive")
def list_archive(p: Principal = Depends(current), db: Session = Depends(get_db)):
    """Archived rooms, conversations and tasks you can see."""
    out = []
    for kind, model in trash.MODELS.items():
        rows = db.scalars(
            select(model)
            .where(model.archived_at.is_not(None), model.deleted_at.is_(None))
            .order_by(model.archived_at.desc())
        )
        for obj in rows:
            room_id = obj.id if kind == "rooms" else obj.room_id
            if not p.can("rooms", "view", room_id):
                continue
            if kind == "conversations" and not can_see_conversation(p, obj):
                continue
            room = obj if kind == "rooms" else db.get(Room, room_id)
            out.append(
                {
                    "kind": kind,
                    "id": obj.id,
                    "name": obj.name if kind == "rooms" else obj.title,
                    "room_id": room_id,
                    "room_name": room.name if room else "",
                    "archived_at": obj.archived_at,
                    "can_manage": _may_manage(db, p, kind, obj),
                }
            )
    return {"items": out}
