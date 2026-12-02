"""Version history (diff against the previous version, restore) of rooms' settings, custom tools and saved templates.

Agents have their own endpoints in api/agents.py; all of them restore by saving a new version (history stays).
"""

import copy

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..access import Principal
from ..db import get_db
from ..models import Floor, KnowledgeBase, ObjectVersion, Room, User
from ..room_io import export_room, template_snapshot, template_versions, update_template
from ..versions import ROOM_FIELDS, TOOL_FIELDS, object_changed
from . import custom_tools as tools_api
from . import rooms as rooms_api
from .auth import current, require_auth
from .guards import room_for
from .schemas import RoomIn

router = APIRouter(prefix="/api", tags=["versions"], dependencies=[Depends(require_auth)])


def _names(db: Session) -> dict[str, str]:
    return {u.id: u.display_name or u.username for u in db.scalars(select(User))}


def _rows(db: Session, kind: str, object_id: str) -> list[ObjectVersion]:
    return list(
        db.scalars(
            select(ObjectVersion)
            .where(ObjectVersion.kind == kind, ObjectVersion.object_id == object_id)
            .order_by(ObjectVersion.version.desc())
        )
    )


def _list(db: Session, kind: str, object_id: str, fields: tuple[str, ...]) -> list[dict]:
    rows, names = _rows(db, kind, object_id), _names(db)
    return [
        {
            "version": row.version,
            "created_at": row.created_at,
            "user": names.get(row.user_id) if row.user_id else None,
            "note": row.note,
            "changed": object_changed(fields, rows[i + 1].snapshot if i + 1 < len(rows) else None, row.snapshot),
        }
        for i, row in enumerate(rows)
    ]


def _detail(db: Session, kind: str, object_id: str, number: int) -> dict:
    rows = _rows(db, kind, object_id)
    for i, row in enumerate(rows):
        if row.version == number:
            previous = rows[i + 1] if i + 1 < len(rows) else None
            return {
                "version": row.version,
                "created_at": row.created_at,
                "snapshot": row.snapshot,
                "previous": previous.snapshot if previous else None,
                "previous_version": previous.version if previous else None,
            }
    raise HTTPException(404, "Version not found")


def _commit_restored(db: Session, number: int) -> None:
    db.info["version_note"] = f"restored version {number}"
    try:
        db.commit()
    finally:
        db.info.pop("version_note", None)


# --- rooms ---------------------------------------------------------------------------------


@router.get("/rooms/{room_id}/versions")
def room_versions(room_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    room_for(db, p, room_id)
    return _list(db, "room", room_id, ROOM_FIELDS)


@router.get("/rooms/{room_id}/versions/{number}")
def room_version(room_id: str, number: int, p: Principal = Depends(current), db: Session = Depends(get_db)):
    room_for(db, p, room_id)
    return _detail(db, "room", room_id, number)


@router.post("/rooms/{room_id}/versions/{number}/restore")
def restore_room(room_id: str, number: int, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """The room's settings as they were (its agents keep their own versions)."""
    room = room_for(db, p, room_id, "edit")
    snap = copy.deepcopy(_detail(db, "room", room_id, number)["snapshot"])
    # What no longer exists is left out rather than failing the restore.
    snap["kb_ids"] = [k for k in snap.get("kb_ids") or [] if db.get(KnowledgeBase, k) is not None]
    parent = db.get(Room, snap.get("parent_room_id")) if snap.get("parent_room_id") else None
    if parent is None or parent.deleted_at is not None:
        snap["parent_room_id"] = None
    if snap.get("floor_id") and db.get(Floor, snap["floor_id"]) is None:
        snap["floor_id"] = None
    body = RoomIn(**{k: v for k, v in snap.items() if k in ROOM_FIELDS and v is not None or k == "floor_id"})
    rooms_api._apply(db, room, body, p)
    _commit_restored(db, number)
    db.refresh(room)
    return rooms_api._out(room, p)


# --- custom tools ------------------------------------------------------------------------------


@router.get("/custom-tools/{tool_id}/versions")
def tool_versions(tool_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    tools_api._tool(db, p, tool_id)
    return _list(db, "custom_tool", tool_id, TOOL_FIELDS)


@router.get("/custom-tools/{tool_id}/versions/{number}")
def tool_version(tool_id: str, number: int, p: Principal = Depends(current), db: Session = Depends(get_db)):
    tools_api._tool(db, p, tool_id)
    return _detail(db, "custom_tool", tool_id, number)


@router.post("/custom-tools/{tool_id}/versions/{number}/restore")
def restore_tool(tool_id: str, number: int, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """The tool as it was; its secrets stay the current ones."""
    tool = tools_api._tool(db, p, tool_id, "edit")
    snap = _detail(db, "custom_tool", tool_id, number)["snapshot"]
    if snap.get("allow_private") and not tool.allow_private and not p.server_level("custom_tools", "edit"):
        snap = {**snap, "allow_private": False}
    body = tools_api.CustomToolIn(**{k: v for k, v in snap.items() if k in TOOL_FIELDS and v is not None})
    tools_api._apply(db, tool, body, p)
    _commit_restored(db, number)
    return tools_api._out(db, tool, p, detail=True)


# --- saved templates ---------------------------------------------------------------------------


class TemplateUpdateIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    # Save the team again from this room (otherwise only name and description change).
    room_id: str | None = None


def _template_history(tid: str) -> list[dict]:
    history = template_versions(tid)
    if history is None:
        raise HTTPException(404, "Template not found (built-in templates have no versions)")
    return history


def _templates_view(p: Principal) -> None:
    if not (p.can("templates", "view") or p.can("rooms", "edit")):
        raise HTTPException(403, "forbidden")


@router.put("/templates/{template_id}")
def update(template_id: str, body: TemplateUpdateIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    p.require("templates", "edit")
    data = export_room(db, room_for(db, p, body.room_id)) if body.room_id else None
    out = update_template(template_id, body.name.strip(), body.description, data, p.user_id)
    if out is None:
        raise HTTPException(404, "Template not found (built-in templates cannot be changed)")
    return out


@router.get("/templates/{template_id}/versions")
def template_history(template_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    _templates_view(p)
    history, names = _template_history(template_id), _names(db)
    fields = ("name", "description", "room", "agents")
    out = []
    for i, item in enumerate(history):
        previous = template_snapshot(history[i + 1]) if i + 1 < len(history) else None
        out.append(
            {
                "version": item["version"],
                "created_at": item.get("saved_at"),
                "user": names.get(item.get("user_id")) if item.get("user_id") else None,
                "note": item.get("note") or "",
                "changed": object_changed(fields, previous, template_snapshot(item)),
            }
        )
    return out


@router.get("/templates/{template_id}/versions/{number}")
def template_version(template_id: str, number: int, p: Principal = Depends(current)):
    _templates_view(p)
    history = _template_history(template_id)
    for i, item in enumerate(history):
        if item["version"] == number:
            previous = history[i + 1] if i + 1 < len(history) else None
            return {
                "version": number,
                "created_at": item.get("saved_at"),
                "snapshot": template_snapshot(item),
                "previous": template_snapshot(previous) if previous else None,
                "previous_version": previous["version"] if previous else None,
            }
    raise HTTPException(404, "Version not found")


@router.post("/templates/{template_id}/versions/{number}/restore")
def restore_template(template_id: str, number: int, p: Principal = Depends(current)):
    p.require("templates", "edit")
    item = next((x for x in _template_history(template_id) if x["version"] == number), None)
    if item is None:
        raise HTTPException(404, "Version not found")
    return update_template(
        template_id, item["name"], item.get("description", ""), item["data"], p.user_id, f"restored version {number}"
    )
