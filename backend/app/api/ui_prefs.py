"""Personal UI preferences of the signed-in user (in this building): pinned rooms, recently opened rooms and
conversations, the order and hidden items of the menu, and how lists are sorted. Only ever your own."""

from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..access import Principal
from ..accounts import get_account
from ..alpha_db import Account, AlphaSession
from ..db import get_db
from ..models import Conversation, Room, User
from .auth import current, require_auth
from .guards import can_see_conversation

router = APIRouter(prefix="/api/me/ui", tags=["ui"], dependencies=[Depends(require_auth)])

MAX_RECENT = 15
MAX_PINNED = 30
SORTS = ("custom", "az", "za", "newest", "oldest", "updated")


class PrefsIn(BaseModel):
    pinned_rooms: list[str] | None = Field(None, max_length=MAX_PINNED)
    # Menu: paths in your order, and the ones you hid (incl. the "pinned" and "recent" blocks).
    nav_order: list[str] | None = Field(None, max_length=60)
    nav_hidden: list[str] | None = Field(None, max_length=60)
    # Per list (rooms, knowledge, prompts, tools, users …): one of SORTS.
    sort: dict[str, str] | None = None
    # Your own order of rooms (drag and drop when sorting is "custom").
    room_order: list[str] | None = Field(None, max_length=2000)
    # Menu groups: "open" = items shown under each group, "collapsed" = only groups, opened by a click.
    nav_style: Literal["open", "collapsed"] | None = None
    # Groups you left opened in the collapsed style.
    nav_open: list[str] | None = Field(None, max_length=20)
    # "simple" hides advanced parts of the UI (model routing, workflows, JSON output, critic, webhooks).
    mode: Literal["simple", "advanced"] | None = None
    # New rooms: a step-by-step wizard instead of the plain form.
    room_wizard: bool | None = None
    # Where the menu sits, and whether it is folded to icons (desktop).
    nav_position: Literal["left", "right", "top", "bottom"] | None = None
    nav_rail: bool | None = None
    motion: Literal["full", "reduced", "off"] | None = None
    # Pages centred on the screen, or next to the menu.
    page_align: Literal["center", "left"] | None = None
    # Look of the app: system light/dark or one of the colour themes.
    # Kept on the account (alpha DB), so it is the same in every building.
    theme: Literal["auto", "light", "dark", "modern", "cool", "vip", "barbie"] | None = None
    # The simple chat (/chat): show every step of a run (agents, delegations, tools, tokens, cost).
    chat_developer: bool | None = None


class RecentIn(BaseModel):
    kind: Literal["room", "conversation"]
    id: str = Field(min_length=1, max_length=32)


def _prefs(user: User) -> dict:
    return dict(user.ui_prefs or {})


def _out(db: Session, p: Principal, user: User) -> dict:
    prefs = _prefs(user)
    pinned = []
    for rid in prefs.get("pinned_rooms") or []:
        room = db.get(Room, rid)
        if room is not None and p.can("rooms", "view", rid):
            pinned.append({"id": rid, "name": room.name, "archived": room.archived_at is not None})
    recent = []
    for item in prefs.get("recent") or []:
        if item.get("kind") == "room":
            room = db.get(Room, item.get("id"))
            if room is None or not p.can("rooms", "view", room.id):
                continue
            recent.append({**item, "name": room.name, "room_id": room.id, "room_name": room.name})
        else:
            conv = db.get(Conversation, item.get("id"))
            if conv is None or conv.deleted_at is not None or not can_see_conversation(p, conv):
                continue
            room = db.get(Room, conv.room_id)
            recent.append(
                {**item, "name": conv.title or "…", "room_id": conv.room_id, "room_name": room.name if room else ""}
            )
    return {
        "pinned_rooms": pinned,
        "recent": recent,
        "nav_order": prefs.get("nav_order") or [],
        "nav_hidden": prefs.get("nav_hidden") or [],
        "sort": prefs.get("sort") or {},
        "room_order": prefs.get("room_order") or [],
        "nav_style": prefs.get("nav_style") or "open",
        "nav_open": prefs.get("nav_open") or [],
        "mode": prefs.get("mode") or "advanced",
        "room_wizard": bool(prefs.get("room_wizard", False)),
        "nav_position": prefs.get("nav_position") or "left",
        "nav_rail": bool(prefs.get("nav_rail", False)),
        "motion": prefs.get("motion") or "full",
        "page_align": prefs.get("page_align") or "center",
        "chat_developer": bool(prefs.get("chat_developer", False)),
        "theme": _theme(p.user_id),
    }


def _theme(account_id: str | None) -> str:
    account = get_account(account_id) if account_id else None
    return (account.theme if account else None) or "auto"


@router.get("")
def get_prefs(p: Principal = Depends(current), db: Session = Depends(get_db)):
    return _out(db, p, db.get(User, p.user_id))


@router.put("")
def set_prefs(body: PrefsIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    user = db.get(User, p.user_id)
    prefs = _prefs(user)
    if body.pinned_rooms is not None:
        ids = list(dict.fromkeys(body.pinned_rooms))
        for rid in ids:
            if db.get(Room, rid) is None or not p.can("rooms", "view", rid):
                raise HTTPException(400, f"Room {rid} not found")
        prefs["pinned_rooms"] = ids
    for key in ("nav_order", "nav_hidden"):
        value = getattr(body, key)
        if value is not None:
            prefs[key] = [str(x)[:100] for x in dict.fromkeys(value)]
    if body.sort is not None:
        for key, value in body.sort.items():
            if value not in SORTS or len(key) > 40:
                raise HTTPException(400, f"Sorting must be one of {', '.join(SORTS)}")
        prefs["sort"] = {**(prefs.get("sort") or {}), **body.sort}
    if body.theme is not None:
        with AlphaSession() as adb:
            account = adb.get(Account, p.user_id)
            if account is not None:
                account.theme = body.theme
                adb.commit()
    for key in (
        "nav_style",
        "nav_open",
        "mode",
        "room_wizard",
        "nav_position",
        "nav_rail",
        "motion",
        "page_align",
        "chat_developer",
    ):
        value = getattr(body, key)
        if value is not None:
            prefs[key] = value
    if body.room_order is not None:
        prefs["room_order"] = list(dict.fromkeys(str(x)[:32] for x in body.room_order))
    user.ui_prefs = prefs
    db.commit()
    return _out(db, p, user)


@router.post("/recent")
def add_recent(body: RecentIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """Remembers that you opened a room or conversation (only things you may see)."""
    if body.kind == "room":
        if db.get(Room, body.id) is None or not p.can("rooms", "view", body.id):
            raise HTTPException(404, "Room not found")
    else:
        conv = db.get(Conversation, body.id)
        if conv is None or conv.deleted_at is not None or not can_see_conversation(p, conv):
            raise HTTPException(404, "Conversation not found")
    user = db.get(User, p.user_id)
    prefs = _prefs(user)
    items = [i for i in prefs.get("recent") or [] if (i.get("kind"), i.get("id")) != (body.kind, body.id)]
    items.insert(0, {"kind": body.kind, "id": body.id, "at": datetime.now(UTC).isoformat()})
    prefs["recent"] = items[:MAX_RECENT]
    user.ui_prefs = prefs
    db.commit()
    return {"ok": True}
