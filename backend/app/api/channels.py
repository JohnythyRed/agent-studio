"""Chat channels of rooms (managed by room editors), their public webhook, and linking chat accounts."""

import json
import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import buildings
from ..access import Principal
from ..channels import guard as guard_policy
from ..channels import service
from ..channels.base import ChannelError, VerifyError, channel_secret
from ..channels.discord import DiscordAdapter
from ..db import SessionLocal, get_db
from ..models import Channel, ChannelIdentity, ChannelMessage
from ..security import encrypt_secret
from .auth import current, require_auth
from .guards import room_for

router = APIRouter(prefix="/api", tags=["channels"], dependencies=[Depends(require_auth)])
public = APIRouter(prefix="/api/channels", tags=["channels"])

KINDS = {
    # kind: (config keys, required config, secret keys, required secrets)
    "slack": (("post_to",), (), ("bot_token", "signing_secret"), ("bot_token", "signing_secret")),
    "discord": (
        ("application_id", "public_key", "guild_id", "post_to", "gateway", "channel_ids"),
        (),
        ("bot_token",),
        (),
    ),
    "teams": (("app_id", "tenant_id"), ("app_id",), ("app_password",), ("app_password",)),
}


class ChannelIn(BaseModel):
    kind: str
    name: str = Field("", max_length=200)
    config: dict[str, Any] = Field(default_factory=dict)
    # None keeps the stored values; a key with "" removes it.
    secret: dict[str, str] | None = None
    guard: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True
    summary: dict[str, Any] | None = None


def _out(db: Session, c: Channel) -> dict[str, Any]:
    secret = channel_secret(c)
    keys = KINDS.get(c.kind, ((), (), (), ()))[2]
    recent = db.scalars(
        select(ChannelMessage).where(ChannelMessage.channel_id == c.id).order_by(ChannelMessage.id.desc()).limit(1)
    ).first()
    return {
        "id": c.id,
        "room_id": c.room_id,
        "kind": c.kind,
        "name": c.name,
        "config": {k: v for k, v in (c.config or {}).items() if k not in ("summary", "post_to_ref")},
        "summary": (c.config or {}).get("summary") or {"enabled": False, "time": "08:30", "timezone": "Europe/Prague"},
        "teams_target_set": bool((c.config or {}).get("post_to_ref")),
        "secrets_set": {k: bool(secret.get(k)) for k in keys},
        "guard": guard_policy.policy(c.guard),
        "enabled": c.enabled,
        "endpoint": f"{buildings.current().prefix}/api/channels/{c.id}/events",
        "last_event_at": c.last_event_at,
        "last_error": c.last_error,
        "last_message_at": recent.at if recent else None,
        "created_at": c.created_at,
    }


def _apply(c: Channel, body: ChannelIn) -> None:
    if body.kind not in KINDS:
        raise HTTPException(400, f"Unknown channel type '{body.kind}'")
    if c.kind and c.kind != body.kind:
        raise HTTPException(400, "The type of a channel cannot be changed")
    config_keys, required, secret_keys, required_secrets = KINDS[body.kind]
    config = {k: str(body.config.get(k) or "").strip() for k in config_keys}
    missing = [k for k in required if not config[k]]
    if missing:
        raise HTTPException(400, f"Missing: {', '.join(missing)}")
    if body.kind == "discord":
        # Gateway: the bot connects out to Discord (no public address); else slash commands via the endpoint.
        config["gateway"] = "true" if config["gateway"].lower() in ("1", "true", "yes", "on") else ""
        config["channel_ids"] = ",".join(x for x in re.split(r"[\s,;]+", config["channel_ids"]) if x.isdigit())
        if config["gateway"]:
            if not config["channel_ids"]:
                raise HTTPException(400, "Missing: channel_ids (the Discord channels of this room)")
        else:
            if not config["application_id"]:
                raise HTTPException(400, "Missing: application_id")
            if not re.fullmatch(r"[0-9a-fA-F]{64}", config["public_key"]):
                raise HTTPException(400, "The Discord public key is 64 hexadecimal characters")
    secret = channel_secret(c)
    for k, v in (body.secret or {}).items():
        if k in secret_keys:
            if v:
                secret[k] = v.strip()
            else:
                secret.pop(k, None)
    missing = [k for k in required_secrets if not secret.get(k)]
    if body.kind == "discord" and config.get("gateway") and not secret.get("bot_token"):
        missing.append("bot_token")
    if missing:
        raise HTTPException(400, f"Missing: {', '.join(missing)}")
    try:
        c.guard = guard_policy.validate(body.guard)
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, str(exc)) from exc
    keep = {k: v for k, v in (c.config or {}).items() if k in ("post_to_ref",)}
    summary = (c.config or {}).get("summary") or {}
    if body.summary is not None:
        time_ = str(body.summary.get("time") or "08:30")
        if not re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", time_):
            raise HTTPException(400, "The summary time is HH:MM")
        summary = {
            "enabled": bool(body.summary.get("enabled")),
            "time": time_,
            "timezone": str(body.summary.get("timezone") or "Europe/Prague"),
            "weekdays_only": bool(body.summary.get("weekdays_only")),
            "last_sent": summary.get("last_sent"),
        }
    c.kind, c.name, c.enabled = body.kind, body.name.strip(), body.enabled
    c.config = {**config, **keep, "summary": summary}
    c.secret = encrypt_secret(json.dumps(secret)) if secret else None


def _channel(db: Session, p: Principal, channel_id: str) -> Channel:
    c = db.get(Channel, channel_id)
    if c is None or not p.can("rooms", "view", c.room_id):
        raise HTTPException(404, "Channel not found")
    p.require("rooms", "edit", c.room_id)
    return c


@router.get("/rooms/{room_id}/channels")
def list_channels(room_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    room_for(db, p, room_id, "edit")
    rows = db.scalars(select(Channel).where(Channel.room_id == room_id).order_by(Channel.created_at))
    return [_out(db, c) for c in rows]


@router.post("/rooms/{room_id}/channels", status_code=201)
def create_channel(room_id: str, body: ChannelIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    room_for(db, p, room_id, "edit")
    c = Channel(room_id=room_id, kind="", created_by=p.user_id)
    _apply(c, body)
    db.add(c)
    db.commit()
    return _out(db, c)


@router.put("/channels/{channel_id}")
def update_channel(channel_id: str, body: ChannelIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    c = _channel(db, p, channel_id)
    _apply(c, body)
    db.commit()
    return _out(db, c)


@router.delete("/channels/{channel_id}", status_code=204)
def delete_channel(channel_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    db.delete(_channel(db, p, channel_id))
    db.commit()


@router.get("/channels/{channel_id}/messages")
def channel_messages(channel_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    _channel(db, p, channel_id)
    rows = db.scalars(
        select(ChannelMessage)
        .where(ChannelMessage.channel_id == channel_id)
        .order_by(ChannelMessage.id.desc())
        .limit(100)
    )
    return [
        {
            "at": m.at,
            "outcome": m.outcome,
            "reason": m.reason,
            "preview": m.preview,
            "run_id": m.run_id,
            "user_id": m.user_id,
        }
        for m in rows
    ]


@router.post("/channels/{channel_id}/discord/commands")
async def register_discord(channel_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    c = _channel(db, p, channel_id)
    if c.kind != "discord":
        raise HTTPException(400, "Not a Discord channel")
    try:
        count = await DiscordAdapter(c).register_commands()
    except ChannelError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"commands": count}


@router.post("/channels/{channel_id}/summary")
async def send_summary(channel_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """Posts the room's task summary to the channel now (to try the setup)."""
    c = _channel(db, p, channel_id)
    text = service.summary_text(db, c.room_id)
    db.expunge(c)
    try:
        await service.adapter_for(c).post_to_channel(text)
    except ChannelError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True}


# --- your linked chat accounts -------------------------------------------------------------------------


@router.get("/me/chat-accounts")
def my_accounts(p: Principal = Depends(current), db: Session = Depends(get_db)):
    rows = db.scalars(select(ChannelIdentity).where(ChannelIdentity.user_id == p.user_id))
    return [
        {"id": r.id, "kind": r.kind, "team_id": r.team_id, "display_name": r.display_name, "created_at": r.created_at}
        for r in rows
    ]


@router.post("/me/chat-link-code", status_code=201)
def link_code(p: Principal = Depends(current), db: Session = Depends(get_db)):
    """A one-time code (15 minutes) to send to the bot: `link <code>`."""
    code = service.new_link_code(db, p.user_id)
    return {"code": code, "minutes": service.LINK_MINUTES}


@router.delete("/me/chat-accounts/{identity_id}", status_code=204)
def unlink(identity_id: int, p: Principal = Depends(current), db: Session = Depends(get_db)):
    row = db.get(ChannelIdentity, identity_id)
    if row is None or row.user_id != p.user_id:
        raise HTTPException(404, "Not found")
    db.delete(row)
    db.commit()


# --- the public webhook the chat platforms call --------------------------------------------------------


@public.post("/{channel_id}/events", include_in_schema=False)
async def events(channel_id: str, request: Request):
    """Slack events and buttons, Discord interactions, Teams activities. Verified by each platform's signature."""
    with SessionLocal() as db:
        channel = db.get(Channel, channel_id)
        if channel is None or not channel.enabled:
            return Response(status_code=404)
        db.expunge(channel)
    body = await request.body()
    headers = {k.lower(): v for k, v in request.headers.items()}
    try:
        parsed = await service.adapter_for(channel).parse(request.url.path, headers, body)
    except VerifyError:
        return Response(status_code=401)
    except (ChannelError, ValueError) as exc:
        return JSONResponse({"error": str(exc)[:200]}, status_code=400)
    for item in parsed.items:
        service.spawn(service.handle(channel_id, item))
    if parsed.response is None:
        return Response(status_code=parsed.status)
    return JSONResponse(parsed.response, status_code=parsed.status)
