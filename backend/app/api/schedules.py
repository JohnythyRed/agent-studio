"""Schedules of a room (timetable, manual, webhook) and the public webhook endpoint."""

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import buildings
from ..access import Principal
from ..db import get_db
from ..models import Schedule
from ..names import check_capacity, ensure_unique
from ..scheduler import ScheduleError, check_webhook_token, fire, new_webhook_token, refresh_next_run, validate_trigger
from .auth import current, require_auth
from .guards import room_for

router = APIRouter(prefix="/api", tags=["schedules"], dependencies=[Depends(require_auth)])
# Webhooks are called by other systems: they authenticate with the secret token in the URL instead.
hooks = APIRouter(prefix="/api/hooks", tags=["webhooks"])


class ScheduleIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    prompt: str = Field("", max_length=50000)
    enabled: bool = True
    trigger: dict[str, Any] = {"type": "daily", "time": "08:00"}
    timezone: str = "Europe/Prague"
    conversation_mode: Literal["new", "ongoing"] = "new"
    auto_approve: bool = False


class ScheduleOut(BaseModel):
    id: str
    room_id: str
    name: str
    prompt: str
    enabled: bool
    trigger: dict[str, Any]
    timezone: str
    conversation_mode: str
    conversation_id: str | None
    auto_approve: bool
    webhook: bool
    webhook_hint: str
    next_run_at: datetime | None
    last_run_at: datetime | None
    last_run_id: str | None
    last_status: str
    created_at: datetime


def _out(s: Schedule) -> ScheduleOut:
    return ScheduleOut(
        **{k: getattr(s, k) for k in ScheduleOut.model_fields if k != "webhook"}, webhook=bool(s.webhook_token_hash)
    )


def _get(db: Session, schedule_id: str, p: Principal) -> Schedule:
    """Your own schedules (with 'use' on the room) or any of a room you edit."""
    schedule = db.get(Schedule, schedule_id)
    if schedule is None or not (
        p.can("rooms", "edit", schedule.room_id)
        or (schedule.user_id == p.user_id and p.can("rooms", "use", schedule.room_id))
    ):
        raise HTTPException(404, "Schedule not found")
    return schedule


def _apply(schedule: Schedule, body: ScheduleIn) -> None:
    try:
        trigger = validate_trigger(body.trigger, body.timezone)
    except (ScheduleError, TypeError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc
    if body.conversation_mode != schedule.conversation_mode:
        schedule.conversation_id = None
    for key in ("name", "prompt", "enabled", "timezone", "conversation_mode", "auto_approve"):
        setattr(schedule, key, getattr(body, key))
    schedule.trigger = trigger
    refresh_next_run(schedule)


@router.get("/rooms/{room_id}/schedules", response_model=list[ScheduleOut])
def list_schedules(room_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    room_for(db, p, room_id, "use")
    query = select(Schedule).where(Schedule.room_id == room_id)
    if not p.can("rooms", "edit", room_id):
        query = query.where(Schedule.user_id == p.user_id)
    rows = db.scalars(query.order_by(Schedule.created_at))
    return [_out(s) for s in rows]


@router.post("/rooms/{room_id}/schedules", response_model=ScheduleOut, status_code=201)
def create_schedule(room_id: str, body: ScheduleIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    room_for(db, p, room_id, "use")
    check_capacity(db, "max_schedules")
    ensure_unique(db, Schedule.name, body.name, Schedule.room_id == room_id, what="schedule in this room")
    schedule = Schedule(room_id=room_id, conversation_mode=body.conversation_mode, user_id=p.user_id)
    _apply(schedule, body)
    db.add(schedule)
    db.commit()
    return _out(schedule)


@router.put("/schedules/{schedule_id}", response_model=ScheduleOut)
def update_schedule(schedule_id: str, body: ScheduleIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    schedule = _get(db, schedule_id, p)
    ensure_unique(
        db,
        Schedule.name,
        body.name,
        Schedule.room_id == schedule.room_id,
        exclude_id=schedule.id,
        what="schedule in this room",
    )
    _apply(schedule, body)
    if not schedule.user_id:  # NULL, or "" from an imported room
        # A schedule imported with a room template has no owner and could never run: whoever edits it adopts it.
        schedule.user_id = p.user_id
    db.commit()
    return _out(schedule)


@router.delete("/schedules/{schedule_id}", status_code=204)
def delete_schedule(schedule_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    db.delete(_get(db, schedule_id, p))
    db.commit()


@router.post("/schedules/{schedule_id}/run", status_code=202)
async def run_now(schedule_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    schedule = _get(db, schedule_id, p)
    try:
        run_id = await fire(schedule.id, "manual")
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc
    db.expire_all()
    return {"run_id": run_id, "schedule": _out(_get(db, schedule_id, p))}


@router.post("/schedules/{schedule_id}/webhook")
def enable_webhook(schedule_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """(Re)generate the webhook token. The full token is returned only now."""
    schedule = _get(db, schedule_id, p)
    token = new_webhook_token(schedule)
    db.commit()
    path = f"{buildings.current().prefix}/api/hooks/{schedule.id}/{token}"
    return {"token": token, "path": path, "schedule": _out(schedule)}


@router.delete("/schedules/{schedule_id}/webhook", response_model=ScheduleOut)
def disable_webhook(schedule_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    schedule = _get(db, schedule_id, p)
    schedule.webhook_token_hash = None
    schedule.webhook_hint = ""
    db.commit()
    return _out(schedule)


@hooks.post("/{schedule_id}/{token}", status_code=202)
async def webhook(schedule_id: str, token: str, request: Request, db: Session = Depends(get_db)):
    schedule = db.get(Schedule, schedule_id)
    # Same answer for an unknown schedule and a wrong token: nothing to probe.
    if schedule is None or not check_webhook_token(schedule, token):
        raise HTTPException(404, "Not found")
    if not schedule.enabled:
        raise HTTPException(409, "This schedule is switched off")
    raw = await request.body()
    payload: Any = None
    if raw:
        try:
            payload = await request.json()
        except ValueError:
            payload = raw.decode("utf-8", errors="replace")
    try:
        run_id = await fire(schedule.id, "webhook", payload)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"run_id": run_id}
