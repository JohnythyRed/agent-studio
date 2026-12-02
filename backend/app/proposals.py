"""Approval queue: everything that would leave the app waits here for a person (one queue for all rooms).

Agents add proposals with the `propose` tool; a person approves (optionally after editing), or rejects with a note,
on the Approvals page. Only an approved e-mail is actually sent – through the e-mail connector named in it, after
two hard checks done by code, not by the model:
- the address is not on the building's do-not-contact list (an opt-out is kept forever),
- the building's daily sending limit (`outreach_daily_limit`, default 30) is not used up – new domains that send
  hundreds of e-mails a day end up in spam.
Every outreach e-mail gets an opt-out line and a List-Unsubscribe header. Other kinds (review replies, posts,
price changes, offers) are marked approved; the person publishes them (or a later connector does).

What the person changed or rejected is fed back: a row in the record table `zpetna_vazba` of the room tree, so the
agents can read it next time (records_find) – "learn from what the client corrected".
"""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import records
from .config import get_settings
from .db import fold
from .models import Connector, Proposal, Room
from .settings_store import get_setting, set_setting

KINDS = ("email", "review_reply", "post", "price_change", "offer", "calendar", "export", "other")
STATUSES = ("pending", "approved", "rejected", "sent", "failed")
SUPPRESSION_KEY = "email_suppression"
LIMIT_KEY = "outreach_daily_limit"
DEFAULT_DAILY_LIMIT = 30
FEEDBACK_TABLE = "zpetna_vazba"
# What an approved proposal does to its record (lead); a sent e-mail moves it to "osloveno" (or keeps a later
# status the e-mail belongs to, e.g. an offer sent by e-mail: record_status in the payload).
APPROVED_STATUS = {"offer": "nabídka schválena"}
OPT_OUT = "\n\n—\nPokud si nepřejete další zprávy, odpovězte prosím „odhlásit“ a už vám nenapíšeme."
MAX_TEXT = 20000


class ProposalError(ValueError):
    pass


def _text(value: Any, limit: int = MAX_TEXT) -> str:
    return str(value or "").strip()[:limit]


def clean_payload(kind: str, payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ProposalError("payload must be an object")
    if kind == "email":
        from .connectors import email

        to = payload.get("to")
        to = to if isinstance(to, list) else [to]
        try:
            addresses = [email.check_address(str(a)) for a in to if str(a or "").strip()]
        except Exception as exc:
            raise ProposalError(str(exc)) from exc
        if not addresses:
            raise ProposalError("An e-mail needs a recipient (to)")
        out = {
            "connector": _text(payload.get("connector"), 200),
            "to": addresses[:10],
            "subject": _text(payload.get("subject"), 250),
            "body": _text(payload.get("body")),
            "attachments": [str(a)[:300] for a in payload.get("attachments") or []][:10],
            "reply_to_message_id": _text(payload.get("reply_to_message_id"), 300),
            "record_status": _text(payload.get("record_status"), 60),
            "variant": _text(payload.get("variant"), 20),
            # Draft only: approval marks it "ready to send", nothing is sent (no connector needed).
            "draft_only": bool(payload.get("draft_only")),
        }
        if not out["subject"] or not out["body"]:
            raise ProposalError("An e-mail needs a subject and a body")
        return out
    clean = json.loads(json.dumps(payload, ensure_ascii=False))
    if len(json.dumps(clean)) > 60000:
        raise ProposalError("payload is too large")
    return clean


def create(
    db: Session,
    room_id: str,
    kind: str,
    title: str,
    payload: Any,
    sources: Any = None,
    record: Any = None,
    run_id: str | None = None,
    agent_name: str = "",
) -> Proposal:
    if kind not in KINDS:
        raise ProposalError(f"Unknown kind '{kind}' – one of {', '.join(KINDS)}")
    title = _text(title, 300)
    if not title:
        raise ProposalError("A proposal needs a title")
    src = []
    for s in sources or []:
        if isinstance(s, dict) and s.get("url"):
            src.append({"title": _text(s.get("title"), 300), "url": _text(s["url"], 1000)})
        elif isinstance(s, str) and s.strip():
            src.append({"title": "", "url": s.strip()[:1000]})
    rec = {}
    if isinstance(record, dict) and record.get("table") and record.get("key"):
        rec = {"table": records.check_table(record["table"]), "key": _text(record["key"], 500)}
    p = Proposal(
        room_id=room_id,
        run_id=run_id,
        agent_name=agent_name[:200],
        kind=kind,
        title=title,
        payload=clean_payload(kind, payload),
        sources=src[:50],
        record=rec,
    )
    if kind == "email":
        blocked = [a for a in p.payload["to"] if is_suppressed(db, a)]
        if blocked:
            raise ProposalError(f"{', '.join(blocked)} asked not to be contacted – no proposal for them, ever")
    db.add(p)
    db.flush()
    return p


def as_dict(p: Proposal, room_name: str = "") -> dict[str, Any]:
    return {
        "id": p.id,
        "room_id": p.room_id,
        "room_name": room_name,
        "run_id": p.run_id,
        "agent_name": p.agent_name,
        "kind": p.kind,
        "title": p.title,
        "payload": p.payload,
        "sources": p.sources,
        "record": p.record,
        "status": p.status,
        "edited": p.edited,
        "note": p.note,
        "result": p.result,
        "decided_by": p.decided_by,
        "decided_at": p.decided_at.isoformat() if p.decided_at else None,
        "created_at": p.created_at.isoformat(),
    }


# --- do-not-contact list and the daily limit ----------------------------------------------------------------


def _norm(address: str) -> str:
    return fold(str(address or "").strip())


def suppressed(db: Session) -> dict[str, dict]:
    value = get_setting(db, SUPPRESSION_KEY)
    return value if isinstance(value, dict) else {}


def is_suppressed(db: Session, address: str) -> bool:
    return _norm(address) in suppressed(db)


def suppress(db: Session, address: str, reason: str = "") -> bool:
    """Adds an address to the do-not-contact list (forever). True = it was new."""
    items = suppressed(db)
    key = _norm(address)
    if not key or "@" not in key:
        raise ProposalError("Not an e-mail address")
    if key in items:
        return False
    items[key] = {"at": datetime.now(UTC).date().isoformat(), "reason": _text(reason, 300)}
    set_setting(db, SUPPRESSION_KEY, items)
    return True


def daily_limit(db: Session) -> int:
    value = get_setting(db, LIMIT_KEY)
    return int(value) if isinstance(value, int | float) and value >= 0 else DEFAULT_DAILY_LIMIT


def sent_today(db: Session) -> int:
    start = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    return db.scalar(
        select(func.count()).where(Proposal.kind == "email", Proposal.status == "sent", Proposal.decided_at >= start)
    )


# --- decisions -----------------------------------------------------------------------------------------------


def _feedback(db: Session, p: Proposal, approved: bool, before: dict[str, Any]) -> None:
    """Edits and rejections become rows the room's agents can learn from."""
    if approved and not p.edited and not p.note:
        return
    owner = records.owner(db, p.room_id)
    data: dict[str, Any] = {"druh": p.kind, "nazev": p.title, "rozhodnuti": "schváleno" if approved else "zamítnuto"}
    if p.note:
        data["poznamka"] = p.note
    if p.edited:
        data["puvodne"] = before
        data["po_uprave"] = p.payload
    stamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M")
    records.save(db, owner, FEEDBACK_TABLE, [{"key": f"{p.kind} | {p.title} | {stamp}", "status": "", "data": data}])


def _move_record(db: Session, p: Proposal, status: str) -> None:
    if not p.record:
        return
    owner = records.owner(db, p.room_id)
    try:
        records.save(db, owner, p.record["table"], [{"key": p.record["key"], "status": status}])
    except records.RecordError:
        pass


async def _send_email(db: Session, p: Proposal) -> str:
    from .connectors import email
    from .connectors.openapi import ConnectorError
    from .security import decrypt_secret

    q = select(Connector).where(Connector.kind == "email", Connector.enabled.is_(True))
    name = p.payload.get("connector")
    c = db.scalar(q.where(Connector.name == name)) if name else db.scalar(q.order_by(Connector.name))
    if c is None:
        raise ProposalError("No enabled e-mail connector" + (f" named '{name}'" if name else "") + " – add one")
    for addr in p.payload["to"]:
        if is_suppressed(db, addr):
            raise ProposalError(f"{addr} asked not to be contacted")
    limit = daily_limit(db)
    if sent_today(db) >= limit:
        raise ProposalError(f"Today's limit of {limit} e-mails is used up – approve it again tomorrow")
    cfg = email.validate_config(c.config or {})
    password = json.loads(decrypt_secret(c.secret)).get("password", "") if c.secret else ""
    workspace = get_settings().workspaces_dir / p.room_id
    files = []
    for rel in p.payload.get("attachments") or []:
        path = (workspace / rel).resolve()
        if workspace.resolve() not in path.parents or not path.is_file():
            raise ProposalError(f"Attachment '{rel}' is not in the room's files")
        files.append(path)
    try:
        to = email.recipients(p.payload["to"], cfg)
        msg = email.build_message(cfg, to, p.payload["subject"], p.payload["body"] + OPT_OUT, attachments=files)
        msg["List-Unsubscribe"] = f"<mailto:{cfg['from_address']}?subject=odhlasit>"
        if p.payload.get("reply_to_message_id"):
            msg["In-Reply-To"] = p.payload["reply_to_message_id"]
            msg["References"] = p.payload["reply_to_message_id"]
        message_id = await email.send(cfg, password, c.allow_private, msg)
    except ConnectorError as exc:
        raise ProposalError(str(exc)) from exc
    return f"Sent to {', '.join(to)} ({message_id})"


async def decide(
    db: Session,
    p: Proposal,
    approved: bool,
    user_id: str | None,
    note: str = "",
    payload: dict[str, Any] | None = None,
) -> Proposal:
    if p.status not in ("pending", "failed"):
        raise ProposalError(f"This proposal is already {p.status}")
    before = dict(p.payload)
    if payload is not None:
        new = clean_payload(p.kind, payload)
        if new != p.payload:
            p.payload, p.edited = new, True
    p.note = _text(note, 5000)
    p.decided_by, p.decided_at = user_id, datetime.now(UTC)
    if not approved:
        p.status = "rejected"  # the record (lead) stays where it is; the note becomes feedback
    elif p.kind == "email" and p.payload.get("draft_only"):
        p.status, p.result = "approved", "Připraveno k odeslání (návrh, nic nebylo odesláno)"
        _move_record(db, p, "připraveno k odeslání")
    elif p.kind == "email":
        try:
            p.result = await _send_email(db, p)
            p.status = "sent"
            _move_record(db, p, str(p.payload.get("record_status") or "osloveno"))
        except ProposalError as exc:
            p.status, p.result = "failed", str(exc)
    else:
        p.status = "approved"
        if p.kind in APPROVED_STATUS:
            _move_record(db, p, APPROVED_STATUS[p.kind])
    if p.status != "failed":
        _feedback(db, p, approved, before)
    db.flush()
    return p


def counts(db: Session, room_ids: list[str] | None = None) -> dict[str, int]:
    q = select(Proposal.status, func.count()).group_by(Proposal.status)
    if room_ids is not None:
        q = q.where(Proposal.room_id.in_(room_ids))
    return dict(db.execute(q).all())


def room_names(db: Session, ids: set[str]) -> dict[str, str]:
    return dict(db.execute(select(Room.id, Room.name).where(Room.id.in_(ids))).all()) if ids else {}


def stale(days: int) -> datetime:
    return datetime.now(UTC) - timedelta(days=days)
