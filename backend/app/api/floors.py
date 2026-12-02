"""Floors: named groups of rooms on the Rooms page ("patra"). Only for orientation – no permissions of their own.

Creating, renaming, reordering and deleting floors needs the rooms edit right for all rooms; putting a
room on a floor needs edit on that room. You see the floors that hold rooms you can see (all of them
if you manage all rooms).
"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..access import Principal
from ..db import get_db
from ..engine.runner import floor_month_cost
from ..models import Floor, Room
from ..names import ensure_unique
from .auth import current, require_auth
from .guards import room_for

router = APIRouter(prefix="/api", tags=["floors"], dependencies=[Depends(require_auth)])


class FloorIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    position: float | None = None
    # Monthly budget of the floor's rooms (USD); left out = unchanged, null = no budget.
    budget_usd: float | None = Field(None, ge=0)


class FloorOrder(BaseModel):
    floor_ids: list[str] = Field(max_length=500)


class RoomFloor(BaseModel):
    floor_id: str | None = None


def _out(f: Floor, rooms: int = 0, db: Session | None = None) -> dict:
    out = {
        "id": f.id,
        "name": f.name,
        "position": f.position,
        "rooms": rooms,
        "budget_usd": f.budget_usd,
        "created_at": f.created_at,
    }
    if db is not None:
        out["spent_month_usd"] = round(floor_month_cost(db, f.id), 4)
    return out


def _floor(db: Session, floor_id: str) -> Floor:
    floor = db.get(Floor, floor_id)
    if floor is None:
        raise HTTPException(404, "Floor not found")
    return floor


@router.get("/floors")
def list_floors(p: Principal = Depends(current), db: Session = Depends(get_db)):
    counts: dict[str | None, int] = {}
    for room in db.scalars(select(Room)):
        if p.can("rooms", "view", room.id):
            counts[room.floor_id] = counts.get(room.floor_id, 0) + 1
    manage = p.can("rooms", "edit")
    floors = db.scalars(select(Floor).order_by(Floor.position, Floor.created_at))
    return [_out(f, counts.get(f.id, 0), db) for f in floors if manage or counts.get(f.id)]


@router.post("/floors", status_code=201)
def create_floor(body: FloorIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    p.require("rooms", "edit")
    ensure_unique(db, Floor.name, body.name, what="floor")
    last = db.scalar(select(func.max(Floor.position))) or 0
    floor = Floor(
        name=body.name.strip(),
        position=body.position if body.position is not None else last + 1,
        budget_usd=body.budget_usd,
    )
    db.add(floor)
    db.commit()
    return _out(floor)


@router.put("/floors/order")
def order_floors(body: FloorOrder, p: Principal = Depends(current), db: Session = Depends(get_db)):
    p.require("rooms", "edit")
    for i, floor_id in enumerate(body.floor_ids):
        floor = db.get(Floor, floor_id)
        if floor is not None:
            floor.position = i + 1
    db.commit()
    return list_floors(p, db)


@router.put("/floors/{floor_id}")
def update_floor(floor_id: str, body: FloorIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    p.require("rooms", "edit")
    floor = _floor(db, floor_id)
    ensure_unique(db, Floor.name, body.name, exclude_id=floor.id, what="floor")
    floor.name = body.name.strip()
    if body.position is not None:
        floor.position = body.position
    if "budget_usd" in body.model_fields_set:
        floor.budget_usd = body.budget_usd
    db.commit()
    return _out(floor, db=db)


@router.delete("/floors/{floor_id}", status_code=204)
def delete_floor(floor_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """The floor goes; its rooms stay (without a floor)."""
    p.require("rooms", "edit")
    floor = _floor(db, floor_id)
    for room in db.scalars(select(Room).where(Room.floor_id == floor.id)):
        room.floor_id = None
    db.delete(floor)
    db.commit()


@router.put("/rooms/{room_id}/floor")
def set_room_floor(room_id: str, body: RoomFloor, p: Principal = Depends(current), db: Session = Depends(get_db)):
    room = room_for(db, p, room_id, "edit")
    if body.floor_id is not None:
        _floor(db, body.floor_id)
    room.floor_id = body.floor_id
    db.commit()
    return {"id": room.id, "floor_id": room.floor_id}
