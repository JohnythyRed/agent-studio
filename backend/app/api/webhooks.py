"""Outgoing webhooks of a room (managed by its editors)."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import webhooks
from ..access import Principal
from ..db import get_db
from ..models import Webhook
from ..names import ensure_unique
from ..security import decrypt_secret, encrypt_secret
from .auth import current, require_auth
from .guards import room_for
from .schemas import WebhookIn

router = APIRouter(prefix="/api", tags=["webhooks"], dependencies=[Depends(require_auth)])


def _out(h: Webhook, secret: str | None = None) -> dict:
    out = {
        "id": h.id,
        "room_id": h.room_id,
        "name": h.name,
        "url": h.url,
        "events": h.events or [],
        "enabled": h.enabled,
        "last_status": h.last_status,
        "last_sent_at": h.last_sent_at,
        "secret_hint": "whsec_…" + decrypt_secret(h.secret_enc)[-4:],
    }
    if secret:
        out["secret"] = secret  # only right after creating / regenerating
    return out


def _get(db: Session, p: Principal, hook_id: str) -> Webhook:
    hook = db.get(Webhook, hook_id)
    if hook is None or not p.can("rooms", "edit", hook.room_id):
        raise HTTPException(404, "Webhook not found")
    return hook


def _check(body: WebhookIn) -> None:
    if not webhooks.valid_url(body.url):
        raise HTTPException(400, "The URL must start with http:// or https://")


@router.get("/rooms/{room_id}/webhooks")
def list_webhooks(room_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    room_for(db, p, room_id, "edit")
    rows = db.scalars(select(Webhook).where(Webhook.room_id == room_id).order_by(Webhook.created_at))
    return [_out(h) for h in rows]


@router.post("/rooms/{room_id}/webhooks", status_code=201)
def create_webhook(room_id: str, body: WebhookIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    room_for(db, p, room_id, "edit")
    _check(body)
    if body.name.strip():
        ensure_unique(db, Webhook.name, body.name, Webhook.room_id == room_id, what="webhook in this room")
    secret = webhooks.new_secret()
    hook = Webhook(
        room_id=room_id,
        name=body.name,
        url=body.url,
        events=list(dict.fromkeys(body.events)),
        enabled=body.enabled,
        secret_enc=encrypt_secret(secret),
    )
    db.add(hook)
    db.commit()
    return _out(hook, secret)


@router.put("/webhooks/{hook_id}")
def update_webhook(hook_id: str, body: WebhookIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    hook = _get(db, p, hook_id)
    _check(body)
    if body.name.strip():
        ensure_unique(
            db,
            Webhook.name,
            body.name,
            Webhook.room_id == hook.room_id,
            exclude_id=hook.id,
            what="webhook in this room",
        )
    hook.name, hook.url, hook.enabled = body.name, body.url, body.enabled
    hook.events = list(dict.fromkeys(body.events))
    db.commit()
    return _out(hook)


@router.post("/webhooks/{hook_id}/secret")
def regenerate_secret(hook_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    hook = _get(db, p, hook_id)
    secret = webhooks.new_secret()
    hook.secret_enc = encrypt_secret(secret)
    db.commit()
    return _out(hook, secret)


@router.delete("/webhooks/{hook_id}", status_code=204)
def delete_webhook(hook_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    db.delete(_get(db, p, hook_id))
    db.commit()


@router.post("/webhooks/{hook_id}/test")
async def test_webhook(hook_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """Send a test event right away and report the receiver's answer."""
    hook = _get(db, p, hook_id)
    url, secret, room_id = hook.url, decrypt_secret(hook.secret_enc), hook.room_id
    status = await webhooks.deliver(url, secret, "test", {"room": {"id": room_id}, "message": "Agent Studio test"})
    hook.last_status = status
    db.commit()
    ok = status[:1] == "2"
    return {"ok": ok, "status": status}
