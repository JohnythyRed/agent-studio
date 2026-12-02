"""Scheduled runs and webhooks: a background loop fires due schedules of rooms."""

import asyncio
import hashlib
import hmac
import json
import logging
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select

from . import audit, buildings, notifications, tasks, training
from .access import principal_for
from .backup import maybe_auto_backup
from .channels import service as channel_service
from .db import SessionLocal
from .models import Conversation, Room, Schedule, User
from .settings_store import get_setting
from .trash import purge as purge_trash
from .trash import unavailable

log = logging.getLogger(__name__)

TICK_SECONDS = 30
MIN_INTERVAL_MINUTES = 5
BUSY_RETRY = timedelta(minutes=1)
MAX_PAYLOAD_CHARS = 20000


class ScheduleError(ValueError):
    pass


def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name or "Europe/Prague")
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ScheduleError(f"Unknown time zone '{name}'") from exc


def _hm(value: str) -> tuple[int, int]:
    try:
        hour, minute = (int(x) for x in str(value).split(":")[:2])
    except ValueError as exc:
        raise ScheduleError(f"Invalid time '{value}' (use HH:MM)") from exc
    if not (0 <= hour < 24 and 0 <= minute < 60):
        raise ScheduleError(f"Invalid time '{value}' (use HH:MM)")
    return hour, minute


def validate_trigger(trigger: dict[str, Any], timezone: str) -> dict[str, Any]:
    """Normalised trigger; raises ScheduleError for nonsense."""
    _zone(timezone)
    kind = trigger.get("type")
    if kind == "interval":
        minutes = int(trigger.get("minutes") or 0)
        if minutes < MIN_INTERVAL_MINUTES:
            raise ScheduleError(f"The interval must be at least {MIN_INTERVAL_MINUTES} minutes")
        return {"type": "interval", "minutes": minutes}
    if kind == "daily":
        hour, minute = _hm(trigger.get("time", ""))
        return {"type": "daily", "time": f"{hour:02d}:{minute:02d}"}
    if kind == "weekly":
        days = sorted({int(d) for d in trigger.get("days") or [] if 0 <= int(d) <= 6})
        if not days:
            raise ScheduleError("Pick at least one day of the week")
        hour, minute = _hm(trigger.get("time", ""))
        return {"type": "weekly", "days": days, "time": f"{hour:02d}:{minute:02d}"}
    if kind == "monthly":
        try:
            day = int(trigger.get("day") or 1)
        except (TypeError, ValueError) as exc:
            raise ScheduleError("The day of the month must be a number") from exc
        if not 1 <= day <= 28:
            raise ScheduleError("Pick a day of the month from 1 to 28 (every month has it)")
        hour, minute = _hm(trigger.get("time", ""))
        return {"type": "monthly", "day": day, "time": f"{hour:02d}:{minute:02d}"}
    if kind == "manual":
        return {"type": "manual"}
    raise ScheduleError(f"Unknown trigger type '{kind}'")


def next_run(trigger: dict[str, Any], timezone: str, after: datetime) -> datetime | None:
    """First moment strictly after `after` (UTC) when the trigger fires; None for manual ones."""
    kind = trigger.get("type")
    if kind == "interval":
        return after + timedelta(minutes=int(trigger["minutes"]))
    if kind not in ("daily", "weekly", "monthly"):
        return None
    zone = _zone(timezone)
    hour, minute = _hm(trigger["time"])
    local = after.astimezone(zone)
    if kind == "monthly":
        year, month = local.year, local.month
        for _ in range(3):
            candidate = datetime(year, month, int(trigger["day"]), hour, minute, tzinfo=zone)
            if candidate > local:
                return candidate.astimezone(UTC)
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)
        return None
    days = set(trigger.get("days") or range(7))
    for offset in range(8):
        day = (local + timedelta(days=offset)).date()
        if day.weekday() not in days:
            continue
        # Built from the wall-clock time, so it stays 08:30 across daylight saving changes.
        candidate = datetime(day.year, day.month, day.day, hour, minute, tzinfo=zone)
        if candidate > local:
            return candidate.astimezone(UTC)
    return None


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_webhook_token(schedule: Schedule) -> str:
    token = secrets.token_urlsafe(32)
    schedule.webhook_token_hash = hash_token(token)
    schedule.webhook_hint = token[-4:]
    return token


def check_webhook_token(schedule: Schedule, token: str) -> bool:
    return bool(schedule.webhook_token_hash) and hmac.compare_digest(schedule.webhook_token_hash, hash_token(token))


def refresh_next_run(schedule: Schedule, now: datetime | None = None) -> None:
    now = now or datetime.now(UTC)
    schedule.next_run_at = next_run(schedule.trigger, schedule.timezone, now) if schedule.enabled else None


def _as_utc(value: datetime | None) -> datetime | None:
    # SQLite returns naive datetimes; they are stored in UTC.
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


async def fire(schedule_id: str, source: str = "schedule", payload: Any = None) -> str:
    """Start a run for the schedule. Raises RuntimeError when the room is busy."""
    from .engine.runner import manager

    with SessionLocal() as db:
        schedule = db.get(Schedule, schedule_id)
        if schedule is None:
            raise LookupError("Schedule not found")
        if why := unavailable(db.get(Room, schedule.room_id)):
            _record(schedule_id, None, f"skipped: {why}")
            raise PermissionError(why)
        # Runs act as the schedule's owner, who must still be allowed to use the room.
        owner = db.get(User, schedule.user_id) if schedule.user_id else None
        if owner is None or not owner.active or not principal_for(owner).can("rooms", "use", schedule.room_id):
            _record(schedule_id, None, "error: the owner of this schedule may no longer run this room")
            raise PermissionError("The owner of this schedule may no longer run this room")
        text = schedule.prompt.strip() or schedule.name
        if payload not in (None, "", {}, []):
            body = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False, indent=2)
            text += f"\n\n<webhook_payload>\n{body[:MAX_PAYLOAD_CHARS]}\n</webhook_payload>"
        ongoing = schedule.conversation_mode == "ongoing" and schedule.conversation_id
        conv = db.get(Conversation, schedule.conversation_id) if ongoing else None
        if conv is None:
            stamp = datetime.now(_zone(schedule.timezone)).strftime("%d. %m. %H:%M")
            conv = Conversation(room_id=schedule.room_id, title=f"⏰ {schedule.name} · {stamp}"[:80], user_id=owner.id)
            db.add(conv)
            db.flush()
            if schedule.conversation_mode == "ongoing":
                conv.title = f"⏰ {schedule.name}"[:80]
                schedule.conversation_id = conv.id
        db.commit()
        conv_id = conv.id
        trigger = {"kind": source, "name": schedule.name, "schedule_id": schedule.id}
        auto_approve = schedule.auto_approve
        owner_id = owner.id
        room_id = schedule.room_id
    try:
        run_id = await manager.start(conv_id, text, trigger=trigger, auto_approve=auto_approve, user_id=owner_id)
    except RuntimeError as exc:
        _record(schedule_id, None, f"busy: {exc}")
        raise
    _record(schedule_id, run_id, "started")
    audit.record(
        f"{'webhook' if source == 'webhook' else 'schedule'}:run",
        source="webhook" if source == "webhook" else "schedule",
        user_id=owner_id,
        source_detail=trigger["name"],
        target_type="run",
        target_id=run_id,
        room_id=room_id,
    )
    return run_id


def _record(schedule_id: str, run_id: str | None, status: str) -> None:
    with SessionLocal() as db:
        schedule = db.get(Schedule, schedule_id)
        if schedule is None:
            return
        schedule.last_status = status[:300]
        if run_id:
            schedule.last_run_id = run_id
            schedule.last_run_at = datetime.now(UTC)
        db.commit()


class Scheduler:
    def __init__(self) -> None:
        # One loop task per event loop (tests and reloads may run several apps in one process).
        self._tasks: dict[int, asyncio.Task] = {}

    def start(self) -> None:
        loop = asyncio.get_running_loop()
        task = self._tasks.get(id(loop))
        if task is None or task.done():
            self._tasks[id(loop)] = loop.create_task(self._loop())

    async def stop(self) -> None:
        task = self._tasks.pop(id(asyncio.get_running_loop()), None)
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def _loop(self) -> None:
        while True:
            for b in buildings.all_buildings(include_archived=False):
                # Each building on its own: its database, files and schedules.
                with buildings.use(b):
                    try:
                        await self.building_tick()
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        log.exception("Scheduler tick failed in building %s", b.slug)
            try:
                # Practice buildings whose access ended are deleted (alpha-level, not per building).
                await asyncio.to_thread(training.cleanup)
            except Exception:
                log.exception("Practice building cleanup failed")
            await asyncio.sleep(TICK_SECONDS)

    async def building_tick(self) -> None:
        await self.tick()
        await tasks.pick_up()
        from . import atlas

        await atlas.tick()  # web atlas scripts on their schedules
        await channel_service.summary_tick()
        await asyncio.to_thread(maybe_auto_backup)
        await asyncio.to_thread(self._housekeeping)

    _last_prune: dict[str, float] = {}

    def _housekeeping(self) -> None:
        """Hourly: drop activity log entries past their retention."""
        import time

        key = buildings.current().id
        if time.monotonic() - self._last_prune.get(key, 0.0) < 3600:
            return
        self._last_prune[key] = time.monotonic()
        with SessionLocal() as db:
            days = int(get_setting(db, "audit_retention_days") or 365)
        audit.prune(days)
        notifications.prune()
        with SessionLocal() as db:
            purge_trash(db)  # 30 days in the trash, then gone for good
        # Due-date reminders: deduplicated per task and day, so the hourly check sends each once.
        notifications.due_tick()

    async def tick(self, now: datetime | None = None) -> list[str]:
        """Fire every due schedule once; returns the started run ids."""
        now = now or datetime.now(UTC)
        with SessionLocal() as db:
            due = [
                s.id
                for s in db.scalars(
                    select(Schedule).where(Schedule.enabled.is_(True), Schedule.next_run_at.is_not(None))
                )
                if _as_utc(s.next_run_at) <= now
            ]
        started = []
        for schedule_id in due:
            retry = False
            try:
                started.append(await fire(schedule_id, "schedule"))
            except RuntimeError:
                retry = True  # the room is busy: try again shortly
            except PermissionError:
                pass  # already recorded on the schedule
            except Exception as exc:
                log.exception("Schedule %s failed to start", schedule_id)
                _record(schedule_id, None, f"error: {exc}")
            with SessionLocal() as db:
                schedule = db.get(Schedule, schedule_id)
                if schedule is not None:
                    # Missed runs (app was off) are not replayed one by one: the next one is from now.
                    schedule.next_run_at = (
                        now + BUSY_RETRY if retry else next_run(schedule.trigger, schedule.timezone, now)
                    )
                    db.commit()
        return started


scheduler = Scheduler()
