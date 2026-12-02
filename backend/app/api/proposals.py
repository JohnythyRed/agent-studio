"""Approval queue API (proposals.py): list, edit and decide what agents want to send out."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import proposals
from ..access import Principal
from ..db import get_db
from ..models import Proposal, Room
from .auth import current, require_auth

router = APIRouter(prefix="/api/proposals", tags=["proposals"], dependencies=[Depends(require_auth)])


class DecisionIn(BaseModel):
    approved: bool
    note: str = Field(default="", max_length=5000)
    payload: dict[str, Any] | None = None  # the edited content


class SuppressIn(BaseModel):
    address: str = Field(min_length=3, max_length=300)
    reason: str = Field(default="", max_length=300)


def _rooms(db: Session, p: Principal) -> list[str]:
    ids = db.scalars(select(Room.id).where(Room.deleted_at.is_(None))).all()
    return [i for i in ids if p.can("rooms", "use", i)]


def _get(db: Session, p: Principal, proposal_id: str) -> Proposal:
    item = db.get(Proposal, proposal_id)
    if item is None or not p.can("rooms", "use", item.room_id):
        raise HTTPException(404, "Proposal not found")
    return item


@router.get("")
def list_proposals(
    status: str | None = Query(default="pending"),
    room_id: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    p: Principal = Depends(current),
    db: Session = Depends(get_db),
):
    rooms = _rooms(db, p)
    q = select(Proposal).where(Proposal.room_id.in_(rooms))
    if room_id:
        q = q.where(Proposal.room_id == room_id)
    if status:
        q = q.where(Proposal.status.in_(status.split(",")))
    items = db.scalars(q.order_by(Proposal.created_at.desc()).limit(limit)).all()
    names = proposals.room_names(db, {i.room_id for i in items})
    return {
        "items": [proposals.as_dict(i, names.get(i.room_id, "")) for i in items],
        "counts": proposals.counts(db, rooms),
        "daily_limit": proposals.daily_limit(db),
        "sent_today": proposals.sent_today(db),
    }


@router.post("/{proposal_id}/decide")
async def decide(proposal_id: str, body: DecisionIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    item = _get(db, p, proposal_id)
    try:
        await proposals.decide(db, item, body.approved, p.user_id, body.note, body.payload)
    except proposals.ProposalError as exc:
        raise HTTPException(400, str(exc)) from exc
    db.commit()
    return proposals.as_dict(item, proposals.room_names(db, {item.room_id}).get(item.room_id, ""))


@router.get("/suppression")
def list_suppressed(p: Principal = Depends(current), db: Session = Depends(get_db)):
    p.require("settings", "view")
    return [{"address": k, **v} for k, v in sorted(proposals.suppressed(db).items())]


@router.post("/suppression", status_code=201)
def add_suppressed(body: SuppressIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    if not _rooms(db, p):
        raise HTTPException(403, "No room you could use")
    try:
        proposals.suppress(db, body.address, body.reason)
    except proposals.ProposalError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True}
