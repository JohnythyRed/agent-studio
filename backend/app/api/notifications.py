"""Notification center: your notifications, how you want to get them, and the building's e-mail (SMTP)."""

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from .. import notifications as center
from ..access import Principal
from ..db import get_db
from ..models import ChannelIdentity, Notification, User
from ..security import encrypt_secret
from ..settings_store import get_setting, set_setting
from ..webhooks import is_private_url
from .auth import current, require_auth

router = APIRouter(prefix="/api", tags=["notifications"], dependencies=[Depends(require_auth)])

EMAIL_RE = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


def _out(n: Notification) -> dict:
    return {
        "id": n.id,
        "kind": n.kind,
        "title": n.title,
        "body": n.body,
        "link": n.link,
        "room_id": n.room_id,
        "data": n.data or {},
        "read": n.read_at is not None,
        "created_at": n.created_at,
    }


@router.get("/notifications")
def list_notifications(
    unread: bool = False,
    kind: str | None = None,
    limit: int = Query(50, ge=1, le=500),
    before: str | None = None,
    p: Principal = Depends(current),
    db: Session = Depends(get_db),
):
    stmt = select(Notification).where(Notification.user_id == p.user_id, Notification.kind != center.DEDUPE_ONLY)
    if unread:
        stmt = stmt.where(Notification.read_at.is_(None))
    if kind:
        stmt = stmt.where(Notification.kind.in_(kind.split(",")))
    if before:
        stmt = stmt.where(Notification.created_at < datetime.fromisoformat(before))
    rows = db.scalars(stmt.order_by(Notification.created_at.desc()).limit(limit)).all()
    unread_count = db.scalar(
        select(func.count()).where(Notification.user_id == p.user_id, Notification.read_at.is_(None))
    )
    return {"items": [_out(n) for n in rows], "unread": unread_count or 0}


@router.get("/notifications/unread")
def unread_count(p: Principal = Depends(current), db: Session = Depends(get_db)):
    count = db.scalar(select(func.count()).where(Notification.user_id == p.user_id, Notification.read_at.is_(None)))
    return {"unread": count or 0}


class ReadIn(BaseModel):
    ids: list[str] = Field(default_factory=list, max_length=1000)
    all: bool = False
    read: bool = True


@router.post("/notifications/read")
def mark_read(body: ReadIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    stmt = update(Notification).where(Notification.user_id == p.user_id)
    if not body.all:
        if not body.ids:
            raise HTTPException(400, "Say which notifications (ids) or all")
        stmt = stmt.where(Notification.id.in_(body.ids))
    db.execute(stmt.values(read_at=datetime.now(UTC) if body.read else None))
    db.commit()
    return unread_count(p, db)


@router.delete("/notifications/{notification_id}", status_code=204)
def delete_notification(notification_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    n = db.get(Notification, notification_id)
    if n is None or n.user_id != p.user_id:
        raise HTTPException(404, "Notification not found")
    db.delete(n)
    db.commit()


# --- preferences ---------------------------------------------------------------------------------------------


class PrefsIn(BaseModel):
    prefs: dict | None = None
    email: str | None = Field(None, max_length=300)


def _prefs_out(db: Session, user: User) -> dict:
    smtp = center.smtp_config(db)
    linked = db.scalars(select(ChannelIdentity.kind).where(ChannelIdentity.user_id == user.id)).all()
    return {
        "kinds": [
            {"id": kind, "label": spec["label"], "description": spec["description"], "default": spec["default"]}
            for kind, spec in center.KINDS.items()
        ],
        "prefs": center.prefs_for(user),
        "email": user.email,
        # What can actually deliver: the building's e-mail and linked chat accounts.
        "email_available": bool(smtp["enabled"] and smtp["host"] and smtp["from_addr"]),
        "chat_accounts": sorted(set(linked)),
    }


@router.get("/me/notifications")
def my_prefs(p: Principal = Depends(current), db: Session = Depends(get_db)):
    return _prefs_out(db, db.get(User, p.user_id))


@router.put("/me/notifications")
def set_my_prefs(body: PrefsIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    import re

    user = db.get(User, p.user_id)
    if body.prefs is not None:
        try:
            user.notify_prefs = {**(user.notify_prefs or {}), **center.check_prefs(body.prefs)}
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    if body.email is not None:
        email = body.email.strip()
        if email and not re.match(EMAIL_RE, email):
            raise HTTPException(400, "That is not an e-mail address")
        user.email = email
    db.commit()
    return _prefs_out(db, user)


@router.post("/me/notifications/test")
def test_me(p: Principal = Depends(current), db: Session = Depends(get_db)):
    """A test notification through every channel you chose for anything."""
    user = db.get(User, p.user_id)
    channels = sorted({c for chosen in center.prefs_for(user).values() for c in chosen}) or ["inapp"]
    center.notify(
        p.user_id,
        "approval",
        {"cs": "Zkušební upozornění", "en": "Test notification"},
        {"cs": "Takhle budou upozornění vypadat.", "en": "This is how notifications will look."},
        link="/notifications",
        channels=channels,
    )
    return {"channels": channels}


# --- the building's e-mail ------------------------------------------------------------------------------------


class SmtpIn(BaseModel):
    enabled: bool = False
    host: str = Field("", max_length=300)
    port: int = Field(587, ge=1, le=65535)
    security: str = "starttls"
    username: str = Field("", max_length=300)
    # None = keep the saved one, "" = remove it.
    password: str | None = Field(None, max_length=500)
    from_addr: str = Field("", max_length=300)
    from_name: str = Field("Agent Studio", max_length=200)


def _smtp_out(db: Session) -> dict:
    cfg = center.smtp_config(db)
    return {**cfg, "has_password": bool(get_setting(db, "smtp_password"))}


@router.get("/settings/smtp")
def read_smtp(p: Principal = Depends(current), db: Session = Depends(get_db)):
    p.require("settings", "view")
    return _smtp_out(db)


@router.put("/settings/smtp")
def write_smtp(body: SmtpIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    import re

    p.require("settings", "edit")
    if body.security not in ("starttls", "ssl", "none"):
        raise HTTPException(400, "security must be starttls, ssl or none")
    host = body.host.strip()
    if host and not re.fullmatch(r"[A-Za-z0-9.\-\[\]:]+", host):
        raise HTTPException(400, "Invalid SMTP host")
    if body.from_addr and not re.match(EMAIL_RE, body.from_addr.strip()):
        raise HTTPException(400, "The sender is not an e-mail address")
    if body.enabled and (not host or not body.from_addr.strip()):
        raise HTTPException(400, "Fill in the server and the sender")
    # A mail server on this machine or the LAN only for those who may reach private networks.
    private = bool(host) and is_private_url(f"smtp://{host}")
    if private and not p.server_level("settings", "edit"):
        raise HTTPException(403, "SMTP servers on private networks are only for trusted buildings")
    set_setting(
        db,
        "smtp",
        {
            "enabled": body.enabled,
            "host": host,
            "port": body.port,
            "security": body.security,
            "username": body.username.strip(),
            "from_addr": body.from_addr.strip(),
            "from_name": body.from_name.strip(),
            "allow_private": private,
        },
    )
    if body.password is not None:
        set_setting(db, "smtp_password", encrypt_secret(body.password) if body.password else "")
    return _smtp_out(db)


@router.post("/settings/smtp/test")
async def test_smtp(p: Principal = Depends(current), db: Session = Depends(get_db)):
    """Sends a test e-mail to your own address."""
    import asyncio

    p.require("settings", "edit")
    user = db.get(User, p.user_id)
    if not user.email:
        raise HTTPException(400, "Set your e-mail address first (Account → Notifications)")
    try:
        await asyncio.to_thread(
            center.send_email, db, user.email, "Agent Studio – test", "The building's e-mail works."
        )
    except center.EmailError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True, "to": user.email}
