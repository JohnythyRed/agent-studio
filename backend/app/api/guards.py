"""Permission checks shared by the API modules."""

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ..access import LEVELS, Principal
from ..models import Conversation, Room, Run


def room_for(db: Session, p: Principal, room_id: str, level: str = "view") -> Room:
    room = db.get(Room, room_id)
    if room is None:
        raise HTTPException(404, "Room not found")
    p.require("rooms", level, room_id)
    return room


def room_level(p: Principal, room_id: str) -> str | None:
    level = p.level("rooms", room_id)
    return next((name for name, value in LEVELS.items() if value == level), None)


def can_see_conversation(p: Principal, conv: Conversation) -> bool:
    """Your own conversations (with at least 'use' on the room), or any of a room you edit."""
    if p.can("rooms", "edit", conv.room_id):
        return True
    return conv.user_id == p.user_id and p.can("rooms", "use", conv.room_id)


def conversation_for(db: Session, p: Principal, conv_id: str) -> Conversation:
    conv = db.get(Conversation, conv_id)
    if conv is None or conv.deleted_at is not None or not can_see_conversation(p, conv):
        raise HTTPException(404, "Conversation not found")
    return conv


def run_for(db: Session, p: Principal, run_id: str) -> Run:
    run = db.get(Run, run_id)
    conv = db.get(Conversation, run.conversation_id) if run else None
    if run is None or conv is None or not can_see_conversation(p, conv):
        raise HTTPException(404, "Run not found")
    return run
