"""What happens with a chat message: link the account, guard it, run the room, answer as its manager.

Only the room's manager speaks in the chat: the team works as usual and its final answer is posted.
Questions of agents and approvals appear as buttons; only the person who started the run (or, if
the channel allows it, editors of the room) may answer them. Messages run as the linked app user:
their permissions, limits and spending apply.
"""

import asyncio
import hashlib
import logging
import re
import secrets
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select

from .. import audit
from .. import tasks as board
from ..access import principal_for
from ..db import SessionLocal
from ..models import (
    Channel,
    ChannelIdentity,
    ChannelMessage,
    ChannelThread,
    Conversation,
    LinkCode,
    Room,
    Task,
    User,
)
from ..names import taken
from . import guard
from .base import Action, Adapter, Button, ChannelError, Message
from .discord import DiscordAdapter
from .slack import SlackAdapter
from .teams import TeamsAdapter

log = logging.getLogger(__name__)

ADAPTERS: dict[str, type[Adapter]] = {"slack": SlackAdapter, "teams": TeamsAdapter, "discord": DiscordAdapter}
LINK_MINUTES = 15
ROOM_WAIT_SECONDS = 600
RUN_WAIT_SECONDS = 3600
_background: set[asyncio.Task] = set()
# (channel id, thread key) -> (run id, question id): the next text there answers the agent's question.
_open_questions: dict[tuple[str, str], tuple[str, str]] = {}
_seen: dict[str, float] = {}

TEXTS = {
    "unlinked": (
        "Ahoj! Ještě nevím, kdo jsi. V Agent Studiu otevři *Můj účet → Propojené chatovací účty*, vygeneruj kód "
        "a pošli mi `link KÓD`.\n_Hi! I don't know you yet: in Agent Studio open My account → Linked chat "
        "accounts, create a code and send me `link CODE`._"
    ),
    "linked": "✅ Účet propojen s uživatelem *{user}*. / Account linked to *{user}*.",
    "bad_code": "Kód neplatí nebo vypršel. / The code is invalid or expired.",
    "task_duplicate": "Úkol „{title}“ už v tomto pokoji je otevřený – zvol jiný název. / "
    "An open task with this title already exists.",
    "no_access": "Nemáš přístup k tomuto pokoji (potřebuješ právo ho používat). / You may not use this room.",
    "refused": "⛔ Zprávu jsem nepředal týmu: {reason}",
    "busy": "⏳ Tým zrovna pracuje, tvoje zpráva je ve frontě. / The team is busy, your message is queued.",
    "working": "🛠️ Pracuji na tom… / Working on it…",
    "help": (
        "*Co umím / What I can do*\n• napiš úkol nebo otázku – odpoví tým pokoje *{room}*\n"
        "• `úkol: …` – přidá úkol na tabuli a tým na něm začne pracovat\n• `souhrn` – stav úkolů\n"
        "• `link KÓD` – propojí tvůj účet s Agent Studiem\n• ve vlákně úkolu `schválit` nebo `vrátit: co změnit`"
    ),
    "task_created": "📋 Úkol přidán: *{title}*{started}",
    "task_review": "📋 Úkol *{title}* je hotový ke kontrole:\n\n{result}",
    "task_done": "✅ Úkol *{title}* je hotový.",
    "task_failed": "⚠️ Úkol *{title}* se nepovedl dokončit – vrátil se do fronty.",
    "not_yours": "Na tohle může odpovědět jen ten, kdo běh spustil. / Only whoever started the run may answer.",
    "approved": "✅ Schváleno ({user}). / Approved.",
    "rejected": "❌ Zamítnuto ({user}). / Rejected.",
    "answered": "💬 Odpověď předána ({user}). / Answer passed on.",
}
INJECTION_TEXT = "zpráva vypadá jako pokus změnit pravidla agentů / looks like an attempt to override the agents: "
REASONS = {
    "not_allowed": "v tomto kanálu nesmíš psát týmu / you may not message the team here",
    "too_long": "zpráva je moc dlouhá / the message is too long",
    "user_rate": "poslal(a) jsi příliš mnoho zpráv za hodinu / too many messages in the last hour",
    "channel_rate": "kanál je teď přetížený, zkus to později / the channel is busy, try later",
    "budget": "dnešní rozpočet kanálu je vyčerpaný / today's budget of the channel is used up",
}


def adapter_for(channel: Channel) -> Adapter:
    return ADAPTERS[channel.kind](channel)


def spawn(coro) -> None:
    task = asyncio.create_task(coro)
    _background.add(task)
    task.add_done_callback(_background.discard)


async def drain(timeout: float = 5) -> None:
    """Wait for the background handling – or until it waits for a person (tests)."""
    from ..engine.runner import manager

    deadline = time.monotonic() + timeout
    while _background and time.monotonic() < deadline:
        await asyncio.wait(list(_background), timeout=0.1)
        if manager.active and all(ctx.pending for ctx in manager.active.values()):
            await asyncio.sleep(0.2)  # the buttons are being posted
            return


# --- account linking ------------------------------------------------------------------------------


def hash_code(code: str) -> str:
    return hashlib.sha256(code.strip().upper().encode()).hexdigest()


def new_link_code(db, user_id: str) -> str:
    code = "AS-" + "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(8))
    db.add(
        LinkCode(
            user_id=user_id, code_hash=hash_code(code), expires_at=datetime.now(UTC) + timedelta(minutes=LINK_MINUTES)
        )
    )
    db.commit()
    return code


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def link(db, kind: str, msg: Message | Action, code: str) -> User | None:
    row = db.scalar(select(LinkCode).where(LinkCode.code_hash == hash_code(code)))
    if row is None or _aware(row.expires_at) < datetime.now(UTC):
        return None
    user = db.get(User, row.user_id)
    db.delete(row)  # one-time
    if user is None or not user.active:
        db.commit()
        return None
    existing = db.scalar(
        select(ChannelIdentity).where(
            ChannelIdentity.kind == kind,
            ChannelIdentity.team_id == msg.team_id,
            ChannelIdentity.external_user_id == msg.user_id,
        )
    )
    if existing:
        existing.user_id, existing.display_name = user.id, msg.user_name
    else:
        db.add(
            ChannelIdentity(
                user_id=user.id,
                kind=kind,
                team_id=msg.team_id,
                external_user_id=msg.user_id,
                display_name=msg.user_name,
            )
        )
    db.commit()
    return user


def identity(db, kind: str, team_id: str, external_user_id: str) -> User | None:
    row = db.scalar(
        select(ChannelIdentity).where(
            ChannelIdentity.kind == kind,
            ChannelIdentity.team_id == team_id,
            ChannelIdentity.external_user_id == external_user_id,
        )
    )
    user = db.get(User, row.user_id) if row else None
    return user if user is not None and user.active else None


# --- incoming -------------------------------------------------------------------------------------


def _log(db, channel: Channel, user: User | None, msg, outcome: str, reason: str = "", run_id: str | None = None):
    row = ChannelMessage(
        channel_id=channel.id,
        user_id=user.id if user else None,
        external_user_id=msg.user_id,
        outcome=outcome,
        reason=reason[:500],
        run_id=run_id,
        preview=(getattr(msg, "text", "") or getattr(msg, "value", ""))[:300],
    )
    db.add(row)
    db.commit()
    return row.id


def _audit(channel: Channel, user: User | None, action: str, **kw) -> None:
    audit.record(
        action,
        source="channel",
        user_id=user.id if user else None,
        username=user.username if user else "",
        source_detail=f"{channel.kind}: {channel.name}",
        room_id=channel.room_id,
        **kw,
    )


async def handle(channel_id: str, item: Message | Action) -> None:
    try:
        if isinstance(item, Action):
            await _action(channel_id, item)
        else:
            await _message(channel_id, item)
    except ChannelError as exc:
        log.warning("Channel %s: %s", channel_id, exc)
        with SessionLocal() as db:
            ch = db.get(Channel, channel_id)
            if ch is not None:
                ch.last_error = str(exc)[:1000]
                db.commit()
    except Exception:
        log.exception("Channel %s failed to handle a message", channel_id)


async def _say(channel: Channel, reply: dict[str, Any], text: str, buttons: list[Button] | None = None):
    return await adapter_for(channel).send(reply, text, buttons)


async def _message(channel_id: str, msg: Message) -> None:
    with SessionLocal() as db:
        channel = db.get(Channel, channel_id)
        if channel is None or not channel.enabled:
            return
        channel.last_event_at = datetime.now(UTC)
        if channel.kind == "teams" and not (channel.config or {}).get("post_to_ref"):
            channel.config = {**(channel.config or {}), "post_to_ref": {**msg.reply, "activity_id": ""}}
        db.commit()
        db.expunge(channel)
        text = msg.text.strip()
        m = re.match(r"^(?:link|propoj(?:it)?)\s+(\S+)$", text, re.I)
        if m:
            with SessionLocal() as db2:
                user = link(db2, channel.kind, msg, m.group(1))
                _log(db2, channel, user, msg, "link", "" if user else "bad code")
            if user:
                _audit(channel, user, "channel:link", target_type="channel", target_id=channel.id)
            await _say(
                channel,
                msg.reply,
                TEXTS["linked"].format(user=user.display_name or user.username) if user else TEXTS["bad_code"],
            )
            return
        user = identity(db, channel.kind, msg.team_id, msg.user_id)
        if user is None:
            _log(db, channel, None, msg, "unlinked")
            await _say(channel, msg.reply, TEXTS["unlinked"])
            return
        principal = principal_for(user)
        if not principal.can("rooms", "use", channel.room_id):
            _log(db, channel, user, msg, "blocked", "no access")
            await _say(channel, msg.reply, TEXTS["no_access"])
            return
        room = db.get(Room, channel.room_id)
        if re.match(r"^(help|nápověda|napoveda|\?)$", text, re.I):
            _log(db, channel, user, msg, "command", "help")
            await _say(channel, msg.reply, TEXTS["help"].format(room=room.name if room else ""))
            return
        if re.match(r"^(souhrn|summary|stav|status)$", text, re.I):
            _log(db, channel, user, msg, "command", "summary")
            await _say(channel, msg.reply, summary_text(db, channel.room_id, principal))
            return
        # An open question of an agent in this thread: the text is the answer.
        pending = _open_questions.get((channel.id, msg.thread_key))
        if pending:
            await _answer(channel, user, msg.reply, msg.thread_key, pending, text)
            return
        # Approve / return the task this thread belongs to.
        reviews = db.scalars(
            select(Task).where(Task.status == "review", Task.source == "channel", Task.room_id == channel.room_id)
        ).all()
        task = next((t for t in reviews if (t.source_ref or {}).get("thread_key") == msg.thread_key), None)
        verdict = re.match(r"^(schv[aá]lit|approve|ok)$|^(vr[aá]tit|return)\s*:\s*(.+)$", text, re.I | re.S)
        if task and verdict:
            await _review(channel, user, msg.reply, task.id, verdict.group(3) is None, verdict.group(3) or "")
            return
        reason, warnings = guard.check(db, channel, user.id, text)
        if reason:
            _log(db, channel, user, msg, "blocked", reason)
            _audit(channel, user, "channel:blocked", details={"reason": reason})
            human = REASONS.get(
                reason, reason.replace("injection: ", "zpráva vypadá jako pokus změnit pravidla agentů: ")
            )
            await _say(channel, msg.reply, TEXTS["refused"].format(reason=human))
            return
        if warnings:
            _audit(channel, user, "channel:flagged", details={"warnings": ", ".join(warnings)})
        task_match = re.match(r"^(?:úkol|ukol|task)\s*:\s*(.+)$", text, re.I | re.S)
        if task_match:
            await _create_task(db, channel, user, msg, task_match.group(1).strip())
            return
        conv_id = _conversation(db, channel, user, msg)
        log_id = _log(db, channel, user, msg, "run")
    wrapped = guard.wrap(text, channel.kind, msg.user_name, warnings)
    await _run(channel, user, msg, conv_id, wrapped, log_id)


def _conversation(db, channel: Channel, user: User, msg: Message) -> str:
    row = db.scalar(
        select(ChannelThread).where(
            ChannelThread.channel_id == channel.id,
            ChannelThread.thread_key == msg.thread_key,
            ChannelThread.user_id == user.id,
        )
    )
    conv = db.get(Conversation, row.conversation_id) if row else None
    if conv is None:
        title = f"💬 {channel.kind}: {msg.text.strip().splitlines()[0][:60]}" if msg.text.strip() else "💬"
        conv = Conversation(room_id=channel.room_id, title=title[:80], user_id=user.id)
        db.add(conv)
        db.flush()
        if row is None:
            row = ChannelThread(
                channel_id=channel.id,
                thread_key=msg.thread_key,
                user_id=user.id,
                conversation_id=conv.id,
                reply_ref=msg.reply,
            )
            db.add(row)
        row.conversation_id = conv.id
    row.reply_ref = msg.reply
    db.commit()
    return conv.id


async def _wait_for_room(room_id: str, channel: Channel, reply: dict[str, Any]) -> None:
    from ..engine.runner import manager

    told = False
    deadline = time.monotonic() + ROOM_WAIT_SECONDS
    while any(ctx.room_id == room_id and not ctx.done for ctx in manager.active.values()):
        if not told:
            await _say(channel, reply, TEXTS["busy"])
            told = True
        if time.monotonic() > deadline:
            raise ChannelError("The room stayed busy for too long")
        await asyncio.sleep(1)


async def _run(channel: Channel, user: User, msg: Message, conv_id: str, text: str, log_id: int | None) -> None:
    from ..engine.runner import manager

    await _wait_for_room(channel.room_id, channel, msg.reply)
    trigger = {"kind": "channel", "name": f"{channel.kind}: {channel.name}", "channel_id": channel.id}
    run_id = await manager.start(conv_id, text, trigger=trigger, user_id=user.id, guard=guard.run_guard(channel))
    with SessionLocal() as db:
        row = db.get(ChannelMessage, log_id) if log_id else None
        if row is not None:
            row.run_id = run_id
            db.commit()
    _audit(channel, user, "channel:run", target_type="run", target_id=run_id)
    await follow(channel, user, run_id, msg.reply, msg.thread_key)


async def follow(channel: Channel, user: User, run_id: str, reply: dict[str, Any], thread_key: str) -> None:
    """Posts the run's questions and approvals as buttons and its final answer."""
    from ..engine.runner import manager

    ctx = manager.active.get(run_id)
    if ctx is None:
        return
    q = ctx.subscribe()
    try:
        backlog = list(ctx.events)  # what happened before we subscribed
        last_seq = 0
        deadline = time.monotonic() + RUN_WAIT_SECONDS
        while True:
            if backlog:
                event = backlog.pop(0)
            else:
                try:
                    event = await asyncio.wait_for(q.get(), timeout=max(1, deadline - time.monotonic()))
                except TimeoutError:
                    return
            if event["seq"] <= last_seq:
                continue  # seen in the backlog already
            last_seq = event["seq"]
            kind, data = event["type"], event["data"]
            who = event.get("agent_name") or ""
            if kind == "approval_required":
                args = ", ".join(f"{k}={str(v)[:80]}" for k, v in (data.get("arguments") or {}).items())
                await _say(
                    channel,
                    reply,
                    f"🔐 *{who}* chce použít `{data['tool']}` ({args[:600]}). Povolit?",
                    [
                        Button("Schválit / Approve", f"approve:{run_id}:{data['approval_id']}"),
                        Button("Zamítnout / Reject", f"reject:{run_id}:{data['approval_id']}", "danger"),
                    ],
                )
            elif kind == "question_asked":
                _open_questions[(channel.id, thread_key)] = (run_id, data["question_id"])
                options = data.get("options") or []
                await _say(
                    channel,
                    reply,
                    f"❓ *{who}*: {data['question']}\n_(odpověz zde ve vlákně / reply here)_",
                    [
                        Button(o[:70], f"answer:{run_id}:{data['question_id']}:{i}", "default")
                        for i, o in enumerate(options[:5])
                    ]
                    or None,
                )
            elif kind == "question_answered":
                _open_questions.pop((channel.id, thread_key), None)
            elif kind == "run_finished":
                _open_questions.pop((channel.id, thread_key), None)
                answer = data.get("answer") or ""
                if data.get("status") != "completed":
                    answer = (answer + "\n\n" if answer else "") + f"⚠️ {data.get('status')}: {data.get('error') or ''}"
                await _say(channel, reply, answer or "…")
                return
    finally:
        ctx.unsubscribe(q)


async def _action(channel_id: str, act: Action) -> None:
    with SessionLocal() as db:
        channel = db.get(Channel, channel_id)
        if channel is None or not channel.enabled:
            return
        db.expunge(channel)
        user = identity(db, channel.kind, act.team_id, act.user_id)
    if user is None:
        await _say(channel, act.reply, TEXTS["unlinked"])
        return
    parts = act.value.split(":")
    if parts[0] in ("approve", "reject") and len(parts) == 3:
        await _decide(channel, user, act.reply, parts[1], parts[2], parts[0] == "approve")
    elif parts[0] == "answer" and len(parts) == 4:
        from ..engine.runner import manager

        ctx = manager.active.get(parts[1])
        entry = (ctx.pending.get(parts[2]) if ctx else None) or {}
        options = entry.get("options") or []
        index = int(parts[3]) if parts[3].isdigit() else -1
        if 0 <= index < len(options):
            await _answer(channel, user, act.reply, act.thread_key, (parts[1], parts[2]), options[index])
    elif parts[0] in ("task_ok",) and len(parts) == 2:
        await _review(channel, user, act.reply, parts[1], True, "")


def _may_answer(channel: Channel, user: User, run_id: str) -> bool:
    from ..models import Run

    with SessionLocal() as db:
        run = db.get(Run, run_id)
    if run is None:
        return False
    if run.user_id == user.id:
        return True
    return guard.policy(channel.guard)["approvals"] == "editors" and principal_for(user).can(
        "rooms", "edit", channel.room_id
    )


async def _decide(channel: Channel, user: User, reply: dict, run_id: str, approval_id: str, approved: bool) -> None:
    from ..engine.runner import manager

    if not _may_answer(channel, user, run_id):
        await _say(channel, reply, TEXTS["not_yours"])
        return
    ctx = manager.active.get(run_id)
    if ctx is not None and ctx.resolve_approval(approval_id, approved):
        _audit(channel, user, "channel:approval", target_type="run", target_id=run_id, details={"approved": approved})
        name = user.display_name or user.username
        await _say(channel, reply, (TEXTS["approved"] if approved else TEXTS["rejected"]).format(user=name))


async def _answer(channel: Channel, user: User, reply: dict, thread_key: str, pending: tuple[str, str], text: str):
    from ..engine.runner import manager

    run_id, question_id = pending
    if not _may_answer(channel, user, run_id):
        await _say(channel, reply, TEXTS["not_yours"])
        return
    ctx = manager.active.get(run_id)
    if ctx is not None and ctx.answer_question(question_id, text):
        _open_questions.pop((channel.id, thread_key), None)
        _audit(channel, user, "channel:answer", target_type="run", target_id=run_id)
        await _say(channel, reply, TEXTS["answered"].format(user=user.display_name or user.username))


# --- tasks ----------------------------------------------------------------------------------------------


async def _create_task(db, channel: Channel, user: User, msg: Message, text: str) -> None:
    title, _, description = text.partition("\n")
    if taken(db, Task.title, title.strip()[:300], Task.room_id == channel.room_id, Task.status != "done"):
        _log(db, channel, user, msg, "blocked", "duplicate task")
        await _say(channel, msg.reply, TEXTS["task_duplicate"].format(title=title.strip()))
        return
    task = Task(
        room_id=channel.room_id,
        title=title.strip()[:300],
        description=description.strip() or title.strip(),
        created_by=user.id,
        source="channel",
        source_ref={"channel_id": channel.id, "reply": msg.reply, "thread_key": msg.thread_key},
        position=float(time.time()),
    )
    db.add(task)
    db.commit()
    _log(db, channel, user, msg, "task")
    _audit(channel, user, "channel:task", target_type="task", target_id=task.id, target_name=task.title)
    started = ""
    try:
        await board.start(task.id, user.id)
        started = "\n🛠️ Tým na něm začal pracovat. / The team started on it."
    except RuntimeError:
        started = "\n⏳ Pokoj teď pracuje – úkol čeká ve frontě. / Queued."
    except (board.TaskError, PermissionError) as exc:
        started = f"\n{exc}"
    await _say(channel, msg.reply, TEXTS["task_created"].format(title=task.title, started=started))


async def _review(channel: Channel, user: User, reply: dict, task_id: str, approve: bool, feedback: str) -> None:
    with SessionLocal() as db:
        task = db.get(Task, task_id)
        if task is None:
            return
        if not (principal_for(user).can("rooms", "edit", task.room_id) or user.id in (task.created_by, task.worked_by)):
            await _say(channel, reply, TEXTS["not_yours"])
            return
        try:
            board.review(db, task, user, approve, feedback)
        except board.TaskError as exc:
            await _say(channel, reply, str(exc))
            return
        db.commit()
        title = task.title
    if approve:
        await _say(channel, reply, TEXTS["task_done"].format(title=title))
    else:
        try:
            await board.start(task_id, user.id, feedback=feedback)
            await _say(channel, reply, "🔁 Vráceno k přepracování. / Returned for rework.")
        except (RuntimeError, board.TaskError, PermissionError) as exc:
            await _say(channel, reply, f"🔁 {exc}")


async def on_task_event(kind: str, info: dict[str, Any]) -> None:
    """Task board listener: tells the chat thread a task came from how it went."""
    with SessionLocal() as db:
        task = db.get(Task, info["task_id"])
        if task is None or task.source != "channel":
            return
        ref = task.source_ref or {}
        channel = db.get(Channel, ref.get("channel_id"))
        if channel is None or not channel.enabled:
            return
        db.expunge(channel)
        title, result, status = task.title, task.result, task.status
    reply = ref.get("reply") or {}
    if status == "review":
        excerpt = result if len(result) < 2500 else result[:2500] + "…"
        await _say(
            channel,
            reply,
            TEXTS["task_review"].format(title=title, result=excerpt),
            [Button("Schválit / Approve", f"task_ok:{info['task_id']}")],
        )
        await _say(channel, reply, "_Pro přepracování napiš `vrátit: co změnit`. / To rework: `return: …`_")
    elif status == "done":
        await _say(channel, reply, TEXTS["task_done"].format(title=title) + f"\n\n{result[:2500]}")
    elif status == "backlog":
        await _say(channel, reply, TEXTS["task_failed"].format(title=title))


# --- summaries --------------------------------------------------------------------------------------------


def summary_text(db, room_id: str, principal=None) -> str:
    room = db.get(Room, room_id)
    rows = db.scalars(select(Task).where(Task.room_id == room_id, Task.deleted_at.is_(None))).all()
    day = datetime.now(UTC) - timedelta(days=1)
    by = {s: [t for t in rows if t.status == s] for s in board.STATUSES}
    done_recent = [t for t in by["done"] if t.done_at and _aware(t.done_at) >= day]
    lines = [
        f"*📊 Souhrn úkolů – {room.name if room else ''}*",
        f"K řešení: {len(by['backlog'])} · Pracuje se: {len(by['in_progress'])} · "
        f"Ke kontrole: {len(by['review'])} · Hotovo za 24 h: {len(done_recent)}",
    ]
    for label, items in (
        ("🛠️ Pracuje se", by["in_progress"]),
        ("👀 Ke kontrole", by["review"]),
        ("✅ Hotovo za 24 h", done_recent),
        ("📋 K řešení", by["backlog"][:10]),
    ):
        if items:
            lines.append(f"\n*{label}*")
            lines.extend(f"• {t.title}" + (f" (termín {t.due_date})" if t.due_date else "") for t in items[:15])
    if not rows:
        lines.append("\nNa tabuli zatím nejsou žádné úkoly.")
    return "\n".join(lines)


async def summary_tick(now: datetime | None = None) -> list[str]:
    """Scheduler loop: channels with a daily summary post it once its time has come."""
    from zoneinfo import ZoneInfo

    now = now or datetime.now(UTC)
    sent = []
    with SessionLocal() as db:
        channels = [
            c
            for c in db.scalars(select(Channel).where(Channel.enabled.is_(True)))
            if ((c.config or {}).get("summary") or {}).get("enabled")
        ]
        due = []
        for c in channels:
            cfg = c.config["summary"]
            try:
                zone = ZoneInfo(cfg.get("timezone") or "Europe/Prague")
            except (KeyError, ValueError):
                zone = ZoneInfo("UTC")
            local = now.astimezone(zone)
            hour, minute = (int(x) for x in str(cfg.get("time") or "08:30").split(":")[:2])
            slot = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if local < slot or (cfg.get("weekdays_only") and local.weekday() >= 5):
                continue
            if cfg.get("last_sent") and datetime.fromisoformat(cfg["last_sent"]) >= slot.astimezone(UTC):
                continue
            c.config = {**c.config, "summary": {**cfg, "last_sent": now.isoformat()}}
            due.append((c.id, summary_text(db, c.room_id)))
        db.commit()
    for channel_id, text in due:
        with SessionLocal() as db:
            channel = db.get(Channel, channel_id)
            db.expunge(channel)
        try:
            await adapter_for(channel).post_to_channel(text)
            sent.append(channel_id)
        except ChannelError as exc:
            log.warning("Summary for channel %s failed: %s", channel_id, exc)
    return sent
