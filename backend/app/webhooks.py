"""Outgoing webhooks: room webhooks and per-request callbacks, signed with HMAC-SHA256.

Every delivery is a JSON POST with the headers
    X-AgentStudio-Event:     run_finished | approval_required | question_asked | test
    X-AgentStudio-Delivery:  unique id
    X-AgentStudio-Signature: sha256=<hex HMAC of "<timestamp>.<body>" with the secret>
    X-AgentStudio-Timestamp: unix seconds (reject old ones to stop replays)
Failed deliveries are retried a few times with growing pauses.
"""

import asyncio
import hashlib
import hmac
import ipaddress
import json
import logging
import secrets
import socket
import time
import uuid
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy import select

from .db import SessionLocal
from .models import Message, Room, Run, Webhook
from .security import decrypt_secret

log = logging.getLogger(__name__)

EVENTS = ("run_finished", "approval_required", "question_asked")
RETRY_DELAYS = (0, 5, 30)  # seconds before each attempt
TIMEOUT = 15
ANSWER_CHARS = 100_000

_tasks: set[asyncio.Task] = set()


def new_secret() -> str:
    return "whsec_" + secrets.token_urlsafe(24)


def sign(secret: str, timestamp: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()


def is_private_url(url: str) -> bool:
    """Whether the URL points to this machine or a private network (resolved now)."""
    host = urlparse(url).hostname or ""
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            return True
    return False


def valid_url(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme in ("http", "https") and bool(parsed.hostname)


async def deliver(url: str, secret: str | None, event: str, payload: dict[str, Any]) -> str:
    """POST with retries; returns a short status text ("200 OK", "error: …")."""
    body = json.dumps({"event": event, **payload}, ensure_ascii=False, default=str).encode()
    delivery = uuid.uuid4().hex
    status = ""
    for delay in RETRY_DELAYS:
        if delay:
            await asyncio.sleep(delay)
        timestamp = str(int(time.time()))
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "AgentStudio-Webhook/1",
            "X-AgentStudio-Event": event,
            "X-AgentStudio-Delivery": delivery,
            "X-AgentStudio-Timestamp": timestamp,
        }
        if secret:
            headers["X-AgentStudio-Signature"] = sign(secret, timestamp, body)
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False) as client:
                resp = await client.post(url, content=body, headers=headers)
            status = f"{resp.status_code} {resp.reason_phrase}".strip()
            if resp.status_code < 500 and resp.status_code != 429:
                return status  # delivered (4xx is the receiver's answer, retrying will not help)
        except httpx.HTTPError as exc:
            status = f"error: {type(exc).__name__}: {exc}"[:300]
    return status


def _spawn(coro) -> None:
    task = asyncio.create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def _to_room_hooks(room_id: str, event: str, payload: dict[str, Any]) -> None:
    with SessionLocal() as db:
        hooks = [
            (h.id, h.url, decrypt_secret(h.secret_enc))
            for h in db.scalars(select(Webhook).where(Webhook.room_id == room_id, Webhook.enabled.is_(True)))
            if event in (h.events or [])
        ]
    for hook_id, url, secret in hooks:
        _spawn(_deliver_and_record(hook_id, url, secret, event, payload))


async def _deliver_and_record(hook_id: str, url: str, secret: str, event: str, payload: dict[str, Any]) -> None:
    status = await deliver(url, secret, event, payload)
    with SessionLocal() as db:
        hook = db.get(Webhook, hook_id)
        if hook is not None:
            hook.last_status = status
            hook.last_sent_at = datetime.now(UTC)
            db.commit()


def run_payload(run_id: str) -> dict[str, Any] | None:
    with SessionLocal() as db:
        run = db.get(Run, run_id)
        if run is None:
            return None
        room = db.get(Room, run.room_id)
        answer = db.scalar(select(Message.content).where(Message.run_id == run_id, Message.role == "assistant"))
        return {
            "run": {
                "id": run.id,
                "status": run.status,
                "error": run.error,
                "room_id": run.room_id,
                "conversation_id": run.conversation_id,
                "user_id": run.user_id,
                "cost_usd": run.cost_usd,
                "input_tokens": run.input_tokens,
                "output_tokens": run.output_tokens,
                "files": run.files or [],
                "trigger": run.trigger,
                "started_at": run.started_at,
                "finished_at": run.finished_at,
            },
            "room": {"id": room.id, "name": room.name} if room else None,
            "answer": (answer or "")[:ANSWER_CHARS],
            "output": run.output,
        }


def run_finished(run_id: str) -> None:
    """Notify the room's webhooks and the run's own callback (fire and forget)."""
    payload = run_payload(run_id)
    if payload is None:
        return
    _spawn(_to_room_hooks(payload["run"]["room_id"], "run_finished", payload))
    with SessionLocal() as db:
        run = db.get(Run, run_id)
        callback = dict(run.callback or {}) if run else {}
    if callback.get("url"):
        secret = decrypt_secret(callback["secret_enc"]) if callback.get("secret_enc") else None
        _spawn(_deliver_callback(run_id, callback["url"], secret, payload))


async def _deliver_callback(run_id: str, url: str, secret: str | None, payload: dict[str, Any]) -> None:
    status = await deliver(url, secret, "run_finished", payload)
    with SessionLocal() as db:
        run = db.get(Run, run_id)
        if run is not None:
            run.callback = {**(run.callback or {}), "status": status}
            db.commit()


def run_event(item: dict[str, Any]) -> None:
    """Approvals and questions (the slim items of engine/bus.py) for room webhooks that want them."""
    if item["type"] in ("approval_required", "question_asked"):
        _spawn(_to_room_hooks(item["room_id"], item["type"], {"notification": item}))


async def drain() -> None:
    """Wait for pending deliveries (shutdown, tests)."""
    if _tasks:
        await asyncio.gather(*list(_tasks), return_exceptions=True)
