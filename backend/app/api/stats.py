"""Statistics of the rooms you can see (stats.py)."""

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import stats
from ..access import Principal
from ..db import get_db
from ..models import Room
from .auth import current, require_auth

router = APIRouter(prefix="/api", tags=["stats"], dependencies=[Depends(require_auth)])


@router.get("/stats")
def get_stats(
    days: int = Query(30, ge=1, le=365),
    room_id: str | None = None,
    floor_id: str | None = None,
    p: Principal = Depends(current),
    db: Session = Depends(get_db),
):
    visible = [r for r in db.scalars(select(Room)) if p.can("rooms", "view", r.id)]
    rooms = visible
    if room_id:
        wanted = set(room_id.split(","))
        rooms = [r for r in rooms if r.id in wanted]
        if not rooms:
            raise HTTPException(404, "Room not found")
    if floor_id:
        rooms = [r for r in rooms if (r.floor_id or "none") == floor_id]
    out = stats.compute(db, [r.id for r in rooms], days)
    out["floors"] = stats.floors(db, {r.id for r in visible}, p.can("rooms", "edit"))
    return out
