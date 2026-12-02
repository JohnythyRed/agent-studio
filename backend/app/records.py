"""Room records: small tables a room's agents keep across runs (tools `records_save`, `records_find`).

A table is just a name (e.g. "positions", "applications", "reports"); its rows have a number (#1, #2 … per
table), a key that identifies the thing (e.g. "ACME | Python developer | Brno"), a status and free JSON data.
Keys are compared normalised (case, accents, punctuation and spaces do not matter), so the same job offer found
on two portals is recorded once. You can browse, edit statuses and delete rows in the room (API `api/records.py`).

Tables are shared by a room tree: they belong to the top room (`owner()`), so the rooms of a package (e.g. lead
search → partner check → outreach → offer under one "Sales" room) pass one object – a lead – along, each room only
adding data and moving its status on.
"""

import json
import re
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .db import fold
from .models import Room, RoomRecord

TABLE = re.compile(r"^[\w-]{1,64}$")
MAX_ITEMS = 100  # per save
MAX_DATA = 20000  # characters of JSON per row
MAX_ROWS = 20000  # per room
STATUS_LEN = 60


class RecordError(ValueError):
    pass


LEGAL_FORM = re.compile(r"\s+(spol s ?r ?o|s ?r ?o|a ?s|k ?s|v ?o ?s|z ?s|ltd|inc|llc|gmbh|se|plc)$")


def owner(db: Session, room_id: str) -> str:
    """The room whose tables a room uses: the top of its room tree (the room itself when it has no parent)."""
    seen = {room_id}
    current = room_id
    while True:
        parent = db.scalar(select(Room.parent_room_id).where(Room.id == current))
        if not parent or parent in seen:
            return current
        seen.add(parent)
        current = parent


def norm_key(key: str) -> str:
    """Case, accents, punctuation, spaces and a trailing legal form (s.r.o., a.s., Ltd …) of each part do not
    matter: "ACME s.r.o. | Python vývojář" == "acme | python vyvojar"."""
    parts = []
    for part in fold(key).split("|"):
        part = " ".join(re.sub(r"[^\w]+", " ", re.sub(r"[.'’]", "", part)).split())
        parts.append(LEGAL_FORM.sub("", part))
    return " | ".join(parts)[:500]


def check_table(name: Any) -> str:
    name = fold(str(name or "").strip()).replace(" ", "_")
    if not TABLE.match(name):
        raise RecordError("A table name has 1–64 letters, digits, _ or - (e.g. positions)")
    return name


def _status(value: Any) -> str:
    return " ".join(str(value or "").split())[:STATUS_LEN]


def _data(value: Any) -> dict[str, Any]:
    if value in (None, ""):
        return {}
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            value = {"text": value}
    if not isinstance(value, dict):
        raise RecordError("data must be an object")
    return value


def save(
    db: Session, room_id: str, table: str, items: list[dict[str, Any]], if_exists: str = "merge", run_id=None
) -> list[dict[str, Any]]:
    """Insert or update rows; returns [{number, key, status, outcome: new|updated|exists}]."""
    table = check_table(table)
    if not isinstance(items, list) or not items:
        raise RecordError("Give at least one item")
    if len(items) > MAX_ITEMS:
        raise RecordError(f"At most {MAX_ITEMS} items at once")
    if if_exists not in ("merge", "replace", "skip"):
        raise RecordError("if_exists is merge, replace or skip")
    count = db.scalar(select(func.count()).select_from(RoomRecord).where(RoomRecord.room_id == room_id)) or 0
    top = (
        db.scalar(
            select(func.max(RoomRecord.number)).where(RoomRecord.room_id == room_id, RoomRecord.table_name == table)
        )
        or 0
    )
    out = []
    seen: dict[str, RoomRecord] = {}
    for item in items:
        if not isinstance(item, dict):
            raise RecordError("Each item is an object with key, data and status")
        key = " ".join(str(item.get("key") or "").split())[:500]
        knorm = norm_key(key)
        if not knorm:
            raise RecordError("Each item needs a key")
        data = _data(item.get("data"))
        row = seen.get(knorm) or db.scalar(
            select(RoomRecord).where(
                RoomRecord.room_id == room_id, RoomRecord.table_name == table, RoomRecord.key_norm == knorm
            )
        )
        if row is None:
            if count >= MAX_ROWS:
                raise RecordError(f"This room already has {MAX_ROWS} records – delete old ones first")
            top += 1
            count += 1
            row = RoomRecord(
                room_id=room_id,
                table_name=table,
                number=top,
                key=key,
                key_norm=knorm,
                status=_status(item.get("status")),
                data=data,
                run_id=run_id,
            )
            outcome = "new"
            db.add(row)
        elif if_exists == "skip":
            outcome = "exists"
        else:
            row.data = data if if_exists == "replace" else {**(row.data or {}), **data}
            if item.get("status") not in (None, ""):
                row.status = _status(item.get("status"))
            row.run_id = run_id or row.run_id
            row.updated_at = datetime.now(UTC)
            outcome = "updated"
        if len(json.dumps(row.data, ensure_ascii=False)) > MAX_DATA:
            raise RecordError(f"The data of '{key}' is too long (max {MAX_DATA} characters as JSON)")
        seen[knorm] = row
        out.append({"number": row.number, "key": row.key, "status": row.status, "outcome": outcome})
    db.flush()
    return out


def query(
    db: Session,
    room_id: str,
    table: str,
    numbers: list[int] | None = None,
    keys: list[str] | None = None,
    status: list[str] | None = None,
    text: str = "",
    since: str = "",
    limit: int = 50,
    offset: int = 0,
) -> tuple[int, list[RoomRecord]]:
    """(total matching, rows newest first)."""
    table = check_table(table)
    q = select(RoomRecord).where(RoomRecord.room_id == room_id, RoomRecord.table_name == table)
    if numbers:
        q = q.where(RoomRecord.number.in_([int(n) for n in numbers]))
    if keys:
        q = q.where(RoomRecord.key_norm.in_([norm_key(k) for k in keys]))
    if status:
        q = q.where(RoomRecord.status.in_([_status(s) for s in status]))
    if since:
        q = q.where(RoomRecord.created_at >= _since(since))
    rows = list(db.scalars(q.order_by(RoomRecord.number.desc())))
    if text.strip():
        words = fold(text).split()
        rows = [r for r in rows if all(w in fold(r.key + " " + json.dumps(r.data, ensure_ascii=False)) for w in words)]
    return len(rows), rows[offset : offset + max(1, min(limit, 500))]


def _since(value: str) -> datetime:
    value = str(value).strip()
    if m := re.fullmatch(r"(\d+)\s*d", value):
        return datetime.now(UTC) - timedelta(days=int(m.group(1)))
    try:
        d = date.fromisoformat(value[:10])
    except ValueError as exc:
        raise RecordError("since is a date (YYYY-MM-DD) or a number of days like 7d") from exc
    return datetime(d.year, d.month, d.day, tzinfo=UTC)


def tables(db: Session, room_id: str) -> list[dict[str, Any]]:
    rows = db.execute(
        select(RoomRecord.table_name, func.count(), func.max(RoomRecord.updated_at))
        .where(RoomRecord.room_id == room_id)
        .group_by(RoomRecord.table_name)
        .order_by(RoomRecord.table_name)
    ).all()
    out = []
    for name, count, updated in rows:
        statuses = db.execute(
            select(RoomRecord.status, func.count())
            .where(RoomRecord.room_id == room_id, RoomRecord.table_name == name)
            .group_by(RoomRecord.status)
        ).all()
        out.append({"name": name, "count": count, "updated_at": updated, "statuses": dict(statuses)})
    return out


def as_dict(r: RoomRecord) -> dict[str, Any]:
    return {
        "id": r.id,
        "table": r.table_name,
        "number": r.number,
        "key": r.key,
        "status": r.status,
        "data": r.data or {},
        "run_id": r.run_id,
        "created_at": r.created_at,
        "updated_at": r.updated_at,
    }


def as_text(r: RoomRecord, max_chars: int = 3000) -> str:
    data = json.dumps(r.data or {}, ensure_ascii=False)
    if len(data) > max_chars:
        data = data[:max_chars] + "…"
    when = r.created_at.date().isoformat() if r.created_at else ""
    return f"#{r.number} [{r.status or '-'}] {r.key} (recorded {when})\n{data}"
