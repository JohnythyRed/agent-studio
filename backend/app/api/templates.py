"""Room export/import and room templates (built-in and saved)."""

import re
import unicodedata
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..access import Principal
from ..db import get_db
from ..models import Room
from ..room_io import (
    ImportError_,
    delete_template,
    export_room,
    get_template,
    import_room,
    list_templates,
    save_template,
)
from .auth import current, require_auth
from .guards import room_for
from .rooms import _out

router = APIRouter(prefix="/api", tags=["templates"], dependencies=[Depends(require_auth)])


class ImportIn(BaseModel):
    data: dict[str, Any]
    name: str | None = Field(None, max_length=200)
    parent_room_id: str | None = None


class FromTemplateIn(BaseModel):
    name: str | None = Field(None, max_length=200)
    lang: str = "cs"
    parent_room_id: str | None = None


class SaveTemplateIn(BaseModel):
    room_id: str
    name: str = Field(min_length=1, max_length=200)
    description: str = ""


def _create(db: Session, data: dict, name: str | None, parent_room_id: str | None, p: Principal) -> dict:
    p.require("rooms", "edit")
    if parent_room_id and (db.get(Room, parent_room_id) is None or not p.can("rooms", "edit", parent_room_id)):
        raise HTTPException(400, "Parent room not found")
    try:
        room, warnings = import_room(db, data, name=name, parent_room_id=parent_room_id, principal=p)
    except (ImportError_, ValueError, TypeError) as exc:
        db.rollback()
        raise HTTPException(400, f"Cannot import: {exc}") from exc
    db.commit()
    db.refresh(room)
    return {"room": _out(room, p), "warnings": warnings}


@router.get("/rooms/{room_id}/export")
def export(room_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    room = room_for(db, p, room_id)
    filename = re.sub(r"[^\w.-]+", "-", room.name, flags=re.UNICODE).strip("-") or "room"
    ascii_name = unicodedata.normalize("NFKD", filename).encode("ascii", "ignore").decode() or "room"
    return JSONResponse(
        export_room(db, room),
        headers={
            "Content-Disposition": f'attachment; filename="{ascii_name}.room.json"; '
            f"filename*=UTF-8''{quote(filename)}.room.json"
        },
    )


@router.post("/rooms/import", status_code=201)
def import_(body: ImportIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    return _create(db, body.data, body.name, body.parent_room_id, p)


@router.get("/templates")
def templates(lang: str = "cs", p: Principal = Depends(current)):
    if not (p.can("templates", "view") or p.can("rooms", "edit")):
        raise HTTPException(403, "forbidden")
    return list_templates(lang)


@router.post("/templates", status_code=201)
def save(body: SaveTemplateIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    p.require("templates", "edit")
    return save_template(body.name, body.description, export_room(db, room_for(db, p, body.room_id)), p.user_id)


@router.delete("/templates/{template_id}", status_code=204)
def delete(template_id: str, p: Principal = Depends(current)):
    p.require("templates", "edit")
    if not delete_template(template_id):
        raise HTTPException(404, "Template not found (built-in templates cannot be deleted)")


@router.post("/templates/{template_id}/rooms", status_code=201)
def create_from_template(
    template_id: str, body: FromTemplateIn, p: Principal = Depends(current), db: Session = Depends(get_db)
):
    data = get_template(template_id, body.lang)
    if data is None:
        raise HTTPException(404, "Template not found")
    return _create(db, data, body.name, body.parent_room_id, p)
