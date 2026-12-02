"""Notification center: per-user notifications in the app, by e-mail (the building's SMTP) or in linked chats.

Every user decides per kind of event how (or whether) they hear about it (`User.notify_prefs`, defaults in KINDS).
Producers call `notify()` (approvals, failed runs, tasks waiting for review, due dates, budget warnings …);
it writes the in-app row and queues e-mail / chat delivery to a background thread, so the caller never waits
for a mail server. Only the user themselves gets their notifications – nobody else's events are forwarded.
"""

import asyncio
import logging
import queue
import smtplib
import ssl
import threading
from datetime import UTC, date, datetime, timedelta
from email.message import EmailMessage
from email.utils import formataddr
from typing import Any

from sqlalchemy import delete, select

from . import buildings
from .db import SessionLocal
from .models import Channel, ChannelIdentity, ChannelThread, Notification, Run, Task, User
from .security import decrypt_secret
from .settings_store import get_setting

log = logging.getLogger(__name__)

CHANNELS = ("inapp", "chat", "email")
# Rows that only remember a dedupe key (the user gets that kind outside the app); never listed.
DEDUPE_ONLY = "_dedupe"
RETENTION_DAYS = 90

KINDS: dict[str, dict[str, Any]] = {
    "approval": {
        "label": {"cs": "Schválení a dotazy", "en": "Approvals and questions"},
        "description": {
            "cs": "Váš běh čeká na schválení nástroje nebo se agent ptá.",
            "en": "Your run waits for a tool approval or an agent asks you something.",
        },
        "default": ["inapp"],
    },
    "run_failed": {
        "label": {"cs": "Selhané běhy", "en": "Failed runs"},
        "description": {
            "cs": "Váš běh skončil chybou nebo narazil na limit.",
            "en": "Your run failed or hit a limit.",
        },
        "default": ["inapp"],
    },
    "run_done": {
        "label": {"cs": "Dokončené běhy na pozadí", "en": "Finished background runs"},
        "description": {
            "cs": "Doběhl váš plán, webhook nebo spuštění přes API.",
            "en": "Your schedule, webhook or API run finished.",
        },
        "default": ["inapp"],
    },
    "task_review": {
        "label": {"cs": "Úkoly ke kontrole", "en": "Tasks to review"},
        "description": {
            "cs": "Tým dokončil úkol, který jste zadali nebo spustili.",
            "en": "The team finished a task you created or started.",
        },
        "default": ["inapp"],
    },
    "task_done": {
        "label": {"cs": "Hotové úkoly", "en": "Tasks done"},
        "description": {
            "cs": "Váš úkol je hotový (schválil ho někdo jiný nebo nepotřeboval kontrolu).",
            "en": "Your task is done (approved by someone else or without review).",
        },
        "default": ["inapp"],
    },
    "task_comment": {
        "label": {"cs": "Poznámky k úkolům", "en": "Task notes"},
        "description": {
            "cs": "Někdo jiný přidal poznámku k vašemu úkolu.",
            "en": "Someone else added a note to your task.",
        },
        "default": ["inapp"],
    },
    "task_due": {
        "label": {"cs": "Termíny úkolů", "en": "Task due dates"},
        "description": {
            "cs": "Vaše otevřené úkoly s termínem zítra nebo po termínu (jednou denně).",
            "en": "Your open tasks due tomorrow or overdue (once a day).",
        },
        "default": ["inapp"],
    },
    "budget": {
        "label": {"cs": "Rozpočet", "en": "Budget"},
        "description": {
            "cs": "Váš běh vyčerpal 80 % svého limitu.",
            "en": "Your run used 80 % of its limit.",
        },
        "default": ["inapp"],
    },
    "eval_regression": {
        "label": {"cs": "Zhoršení v testech", "en": "Test regressions"},
        "description": {
            "cs": "Nové spuštění testové sady dopadlo hůř než předchozí (pokoje, které smíte upravovat).",
            "en": "A new run of a test set scored worse than the previous one (rooms you may edit).",
        },
        "default": ["inapp"],
    },
    "room_failed": {
        "label": {"cs": "Chyby v mých pokojích", "en": "Failures in my rooms"},
        "description": {
            "cs": "Selhal běh kohokoli v pokoji, který smíte upravovat.",
            "en": "Anyone's run failed in a room you can edit.",
        },
        "default": [],
    },
}


def prefs_for(user: User) -> dict[str, list[str]]:
    saved = user.notify_prefs or {}
    out = {}
    for kind, spec in KINDS.items():
        value = saved.get(kind)
        out[kind] = [c for c in value if c in CHANNELS] if isinstance(value, list) else list(spec["default"])
    return out


def check_prefs(raw: Any) -> dict[str, list[str]]:
    if not isinstance(raw, dict):
        raise ValueError("Preferences must be an object {kind: [channels]}")
    out = {}
    for kind, channels in raw.items():
        if kind not in KINDS:
            raise ValueError(f"Unknown notification kind '{kind}'")
        if not isinstance(channels, list) or any(c not in CHANNELS for c in channels):
            raise ValueError(f"Channels must be some of {', '.join(CHANNELS)}")
        out[kind] = list(dict.fromkeys(channels))
    return out


# --- producing ------------------------------------------------------------------------------------------------


Text = str | dict[str, str]  # plain, or {"cs": …, "en": …} picked by the user's language


def pick(text: Text, lang: str) -> str:
    if isinstance(text, dict):
        return text.get(lang) or text.get("cs") or next(iter(text.values()), "")
    return text


def notify(
    user_id: str | None,
    kind: str,
    title: Text,
    body: Text = "",
    link: str = "",
    room_id: str | None = None,
    data: dict | None = None,
    dedupe_key: str | None = None,
    channels: list[str] | None = None,
) -> Notification | None:
    """Notifies one user as they chose for this kind (or through `channels`); returns the in-app row (if any)."""
    if not user_id or kind not in KINDS:
        return None
    try:
        return _notify(user_id, kind, title, body, link, room_id, data or {}, dedupe_key, channels)
    except Exception:  # a notification must never break what produced it
        log.exception("Notification %s for %s failed", kind, user_id)
        return None


def _notify(user_id, kind, title, body, link, room_id, data, dedupe_key, channels) -> Notification | None:
    from .access import principal_for

    with SessionLocal() as db:
        user = db.get(User, user_id)
        if user is None or not user.active:
            return None
        if room_id and not principal_for(user).can("rooms", "view", room_id):
            return None  # lost access to the room meanwhile
        if dedupe_key and db.scalar(
            select(Notification.id).where(Notification.user_id == user_id, Notification.dedupe_key == dedupe_key)
        ):
            return None
        channels = prefs_for(user).get(kind, []) if channels is None else channels
        if not channels:
            return None
        title, body = pick(title, user.language), pick(body, user.language)
        row = None
        if "inapp" in channels:
            row = Notification(
                user_id=user_id,
                kind=kind,
                title=title[:300],
                body=body[:4000],
                link=link[:500],
                room_id=room_id,
                data=data,
                dedupe_key=dedupe_key,
            )
            db.add(row)
            db.commit()
            db.refresh(row)
            db.expunge(row)
            _publish(user_id, row)
        elif dedupe_key:
            # Remember the key even without an in-app row, so e-mails do not repeat.
            db.add(
                Notification(
                    user_id=user_id,
                    kind=DEDUPE_ONLY,
                    title=title[:300],
                    dedupe_key=dedupe_key,
                    read_at=datetime.now(UTC),
                )
            )
            db.commit()
        text = f"{title}\n\n{body}".strip()
        url = absolute_link(db, link)
        if "email" in channels and user.email:
            _queue.put((buildings.current(), "email", {"to": user.email, "subject": title, "text": text, "url": url}))
        if "chat" in channels:
            _queue.put((buildings.current(), "chat", {"user_id": user_id, "text": text, "url": url}))
        _ensure_worker()
        return row


def _publish(user_id: str, row: Notification) -> None:
    from .engine.bus import bus

    bus.publish(
        {
            "type": "inbox",
            "building_id": buildings.current().id,
            "user_id": user_id,
            "room_id": row.room_id,
            "id": row.id,
            "kind": row.kind,
            "title": row.title,
            "link": row.link,
        }
    )


def absolute_link(db, link: str) -> str:
    """The link for outside the app (needs Settings → public address)."""
    base = str(get_setting(db, "public_base_url") or "").rstrip("/")
    if not base or not link:
        return ""
    return f"{base}{buildings.current().prefix}{link}"


# --- run events (called from RunContext.emit) ----------------------------------------------------------------


def run_event(ctx, event: dict[str, Any]) -> None:
    kind, data = event["type"], event["data"]
    if kind in ("approval_required", "question_asked"):
        if kind == "approval_required":
            tool = data.get("tool")
            title = {
                "cs": f"Čeká na schválení: {tool} ({ctx.room_name})",
                "en": f"Approval needed: {tool} ({ctx.room_name})",
            }
        else:
            q = str(data.get("question", ""))[:120]
            title = {"cs": f"Agent se ptá ({ctx.room_name}): {q}", "en": f"An agent asks ({ctx.room_name}): {q}"}
        notify(
            ctx.user_id,
            "approval",
            title,
            body=str(event.get("agent_name") or ""),
            link=f"/rooms/{ctx.room_id}/c/{ctx.conversation_id}",
            room_id=ctx.room_id,
            data={"run_id": ctx.run_id},
        )
    elif kind == "notice" and data.get("kind") == "limit_warning":
        notify(
            ctx.user_id,
            "budget",
            {"cs": f"Rozpočet ({ctx.room_name}): 80 % limitu", "en": f"Budget ({ctx.room_name}): 80 % of the limit"},
            body=str(data.get("text", ""))[:500],
            link=f"/rooms/{ctx.room_id}/c/{ctx.conversation_id}",
            room_id=ctx.room_id,
            data={"run_id": ctx.run_id},
            dedupe_key=f"budget:{ctx.run_id}:{data.get('metric', '')}:{data.get('scope', '')}",
        )
    elif kind == "run_finished":
        _run_finished(ctx, data)


BACKGROUND = ("schedule", "webhook", "manual", "api")


def _run_finished(ctx, data: dict) -> None:
    with SessionLocal() as db:
        run = db.get(Run, ctx.run_id)
        trigger = (run.trigger or {}) if run else {}
    status = data.get("status")
    link = f"/rooms/{ctx.room_id}/c/{ctx.conversation_id}"
    source = trigger.get("kind") or ""
    if source in ("eval", "subroom"):
        return  # reported by their own run (eval results, the parent run)
    if status in ("failed", "limit_reached"):
        name = f" ({trigger['name']})" if trigger.get("name") else ""
        title = {"cs": f"Běh selhal: {ctx.room_name}{name}", "en": f"Run failed: {ctx.room_name}{name}"}
        body = str(data.get("error") or status)
        notify(ctx.user_id, "run_failed", title, body, link, ctx.room_id, {"run_id": ctx.run_id})
        _room_failed(ctx, title, body, link)
    elif status == "completed" and source in BACKGROUND:
        answer = str(data.get("answer") or "")
        what = trigger.get("name") or ctx.room_name
        title = {"cs": f"Doběhlo: {what}", "en": f"Finished: {what}"}
        notify(ctx.user_id, "run_done", title, answer[:600], link, ctx.room_id, {"run_id": ctx.run_id})


def _room_failed(ctx, title: Text, body: str, link: str) -> None:
    from .access import principal_for

    with SessionLocal() as db:
        editors = [
            u.id
            for u in db.scalars(select(User).where(User.active.is_(True)))
            if u.id != ctx.user_id
            and prefs_for(u).get("room_failed")
            and principal_for(u).can("rooms", "edit", ctx.room_id)
        ]
    for uid in editors:
        notify(uid, "room_failed", title, body, link, ctx.room_id, {"run_id": ctx.run_id})


# --- tasks ----------------------------------------------------------------------------------------------------


def task_event(task: Task, kind: str, actor_id: str | None = None, text: str = "") -> None:
    """A task moved to review / done or got a note: its author (and whoever ran it) hear about it."""
    link = f"/tasks?task={task.id}"
    targets = {task.created_by, task.worked_by} if kind == "task_review" else {task.created_by}
    titles = {
        "task_review": {"cs": f"Ke kontrole: {task.title}", "en": f"To review: {task.title}"},
        "task_done": {"cs": f"Hotovo: {task.title}", "en": f"Done: {task.title}"},
        "task_comment": {"cs": f"Poznámka k úkolu: {task.title}", "en": f"Note on the task: {task.title}"},
    }
    for uid in targets - {actor_id, None}:
        notify(uid, kind, titles[kind], text[:1000], link, task.room_id, {"task_id": task.id})


def due_tick(today: date | None = None) -> int:
    """Once a day per task: open tasks due tomorrow or overdue, to their authors."""
    today = today or datetime.now(UTC).date()
    tomorrow = (today + timedelta(days=1)).isoformat()
    sent = 0
    with SessionLocal() as db:
        rows = db.scalars(
            select(Task).where(
                Task.status != "done",
                Task.due_date.is_not(None),
                Task.due_date <= tomorrow,
                Task.deleted_at.is_(None),
                Task.archived_at.is_(None),
            )
        ).all()
        items = [(t.id, t.title, t.due_date, t.created_by, t.room_id) for t in rows]
    for tid, title, due, author, room_id in items:
        late = due < today.isoformat()
        head = (
            {"cs": f"Po termínu ({due}): {title}", "en": f"Overdue ({due}): {title}"}
            if late
            else {"cs": f"Termín zítra: {title}", "en": f"Due tomorrow: {title}"}
        )
        if notify(
            author,
            "task_due",
            head,
            link=f"/tasks?task={tid}",
            room_id=room_id,
            data={"task_id": tid},
            dedupe_key=f"due:{tid}:{today.isoformat()}",
        ):
            sent += 1
    return sent


def prune(days: int = RETENTION_DAYS) -> None:
    cutoff = datetime.now(UTC) - timedelta(days=days)
    with SessionLocal() as db:
        db.execute(delete(Notification).where(Notification.created_at < cutoff))
        db.commit()


# --- delivery (background thread) ----------------------------------------------------------------------------

_queue: queue.Queue = queue.Queue()
_worker: threading.Thread | None = None
_lock = threading.Lock()
# Tests: deliver right away in the caller's thread, and record e-mails instead of sending them.
SYNC = False
OUTBOX: list[dict] | None = None


def _ensure_worker() -> None:
    global _worker
    if SYNC:
        drain()
        return
    with _lock:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_work, name="notifications", daemon=True)
            _worker.start()


def _work() -> None:
    while True:
        item = _queue.get()
        _deliver(*item)


def drain() -> None:
    while True:
        try:
            item = _queue.get_nowait()
        except queue.Empty:
            return
        _deliver(*item)


def _deliver(building, channel: str, payload: dict) -> None:
    try:
        with buildings.use(building):
            if channel == "email":
                with SessionLocal() as db:
                    send_email(db, payload["to"], payload["subject"], _with_link(payload))
            else:
                asyncio.run(_send_chat(payload["user_id"], _with_link(payload)))
    except Exception as exc:
        log.warning("Notification by %s failed: %s", channel, exc)


def _with_link(payload: dict) -> str:
    return payload["text"] + (f"\n\n{payload['url']}" if payload.get("url") else "")


async def _send_chat(user_id: str, text: str) -> None:
    from .channels.service import adapter_for

    with SessionLocal() as db:
        identities = db.scalars(select(ChannelIdentity).where(ChannelIdentity.user_id == user_id)).all()
        jobs = []
        for ident in identities:
            channels = db.scalars(
                select(Channel)
                .where(Channel.kind == ident.kind, Channel.enabled.is_(True))
                .order_by(Channel.created_at)
            ).all()
            # Prefer a channel the user talked in (and where), else any of that platform.
            ref, chosen = None, None
            for ch in channels:
                thread = db.scalars(
                    select(ChannelThread)
                    .where(ChannelThread.channel_id == ch.id, ChannelThread.user_id == user_id)
                    .order_by(ChannelThread.updated_at.desc())
                ).first()
                if thread is not None:
                    ref, chosen = dict(thread.reply_ref or {}), ch
                    break
            chosen = chosen or (channels[0] if channels else None)
            if chosen is not None:
                jobs.append((adapter_for(chosen), ident.external_user_id, ref))
    for adapter, external_id, ref in jobs:
        try:
            await adapter.send_direct(external_id, text, ref)
        except Exception as exc:
            log.warning("Chat notification failed: %s", exc)


# --- e-mail ---------------------------------------------------------------------------------------------------

SMTP_DEFAULT = {
    "enabled": False,
    "host": "",
    "port": 587,
    "security": "starttls",  # starttls | ssl | none
    "username": "",
    "from_addr": "",
    "from_name": "Agent Studio",
    # Set only by someone who may reach private networks (a mail relay on this machine or the LAN).
    "allow_private": False,
}


def smtp_config(db) -> dict:
    return {**SMTP_DEFAULT, **(get_setting(db, "smtp") or {})}


class EmailError(Exception):
    pass


def send_email(db, to: str, subject: str, text: str) -> None:
    cfg = smtp_config(db)
    if not cfg["enabled"] or not cfg["host"] or not cfg["from_addr"]:
        raise EmailError("E-mail is not set up in this building (Settings → E-mail)")
    msg = EmailMessage()
    msg["Subject"] = subject[:200]
    msg["From"] = formataddr((cfg["from_name"] or "", cfg["from_addr"]))
    msg["To"] = to
    msg.set_content(text)
    if OUTBOX is not None:
        OUTBOX.append({"to": to, "subject": subject, "text": text, "host": cfg["host"]})
        return
    from .webhooks import is_private_url

    if not cfg["allow_private"] and is_private_url(f"smtp://{cfg['host']}"):
        raise EmailError("The SMTP server is on a private network")
    token = get_setting(db, "smtp_password")
    password = decrypt_secret(token) if token else ""
    context = ssl.create_default_context()
    port = int(cfg["port"] or (465 if cfg["security"] == "ssl" else 587))
    try:
        if cfg["security"] == "ssl":
            server: smtplib.SMTP = smtplib.SMTP_SSL(cfg["host"], port, timeout=20, context=context)
        else:
            server = smtplib.SMTP(cfg["host"], port, timeout=20)
        with server:
            if cfg["security"] == "starttls":
                server.starttls(context=context)
            if cfg["username"]:
                server.login(cfg["username"], password)
            server.send_message(msg)
    except (OSError, smtplib.SMTPException) as exc:
        raise EmailError(f"SMTP: {exc}") from exc


def eval_finished(eval_run_id: str) -> None:
    """A finished eval run worse than the previous one: its starter and the room's editors hear about it."""
    from .access import principal_for
    from .models import EvalRun, EvalSet
    from .stats import _point, regression

    with SessionLocal() as db:
        er = db.get(EvalRun, eval_run_id)
        if er is None or er.status != "completed":
            return
        prev = db.scalars(
            select(EvalRun)
            .where(
                EvalRun.set_id == er.set_id,
                EvalRun.status == "completed",
                EvalRun.id != er.id,
                EvalRun.started_at < er.started_at,
            )
            .order_by(EvalRun.started_at.desc())
        ).first()
        if prev is None:
            return
        worse = regression(_point(prev), _point(er))
        if not worse:
            return
        eval_set = db.get(EvalSet, er.set_id)
        name = eval_set.name if eval_set else er.set_id
        targets = {er.user_id} | {
            u.id
            for u in db.scalars(select(User).where(User.active.is_(True)))
            if principal_for(u).can("rooms", "edit", er.room_id)
        }
        room_id, set_id = er.room_id, er.set_id
    for uid in targets - {None}:
        notify(
            uid,
            "eval_regression",
            {"cs": f"Zhoršení v testech: {name}", "en": f"Test regression: {name}"},
            "; ".join(worse),
            f"/rooms/{room_id}/evals",
            room_id,
            {"eval_run_id": eval_run_id, "set_id": set_id},
        )
