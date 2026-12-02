"""Activity log: list with filters and CSV export. Everybody sees their own entries; 'audit: view' sees all."""

import csv
import io
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .. import audit
from ..access import Principal
from ..db import get_db
from ..models import AuditEntry
from .auth import current, require_auth

router = APIRouter(prefix="/api/audit", tags=["audit"], dependencies=[Depends(require_auth)])


def _query(
    p: Principal,
    user_id: str | None,
    source: str | None,
    action: str | None,
    room_id: str | None,
    since: datetime | None,
    until: datetime | None,
    q: str | None,
    before_id: int | None,
):
    stmt = select(AuditEntry)
    if not p.can("audit", "view"):
        stmt = stmt.where(AuditEntry.user_id == p.user_id)
    elif user_id:
        stmt = stmt.where(AuditEntry.user_id == user_id)
    if source:
        stmt = stmt.where(AuditEntry.source == source)
    if action:
        stmt = stmt.where(AuditEntry.action.contains(action))
    if room_id:
        stmt = stmt.where(AuditEntry.room_id == room_id)
    if since:
        stmt = stmt.where(AuditEntry.at >= since)
    if until:
        stmt = stmt.where(AuditEntry.at <= until)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(
            or_(
                AuditEntry.username.ilike(like),
                AuditEntry.target_name.ilike(like),
                AuditEntry.source_detail.ilike(like),
                AuditEntry.action.ilike(like),
                AuditEntry.target_id == q,
            )
        )
    if before_id:
        stmt = stmt.where(AuditEntry.id < before_id)
    return stmt.order_by(AuditEntry.id.desc())


def _out(e: AuditEntry) -> dict:
    return {
        "id": e.id,
        "at": e.at,
        "user_id": e.user_id,
        "username": e.username,
        "source": e.source,
        "source_detail": e.source_detail,
        "action": e.action,
        "label": audit.label(e.action),
        "status": e.status,
        "ok": e.status is None or e.status < 400,
        "target_type": e.target_type,
        "target_id": e.target_id,
        "target_name": e.target_name,
        "room_id": e.room_id,
        "ip": e.ip,
        "details": e.details or {},
    }


Filters = dict


def _filters(
    user_id: str | None = None,
    source: str | None = None,
    action: str | None = None,
    room_id: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    q: str | None = None,
    before_id: int | None = None,
) -> Filters:
    return locals()


@router.get("")
def list_entries(
    f: Filters = Depends(_filters),
    limit: int = Query(100, ge=1, le=500),
    p: Principal = Depends(current),
    db: Session = Depends(get_db),
):
    rows = db.scalars(_query(p, **f).limit(limit + 1)).all()
    return {
        "items": [_out(e) for e in rows[:limit]],
        "next_before_id": rows[limit - 1].id if len(rows) > limit else None,
        "all_users": p.can("audit", "view"),
    }


@router.get("/export.csv")
def export_csv(f: Filters = Depends(_filters), p: Principal = Depends(current), db: Session = Depends(get_db)):
    rows = db.scalars(_query(p, **f).limit(50_000)).all()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        ["time", "user", "source", "source detail", "action", "status", "target", "target id", "room id", "ip"]
    )
    for e in rows:
        writer.writerow(
            [
                e.at.isoformat(),
                e.username,
                e.source,
                e.source_detail,
                audit.label(e.action)["en"],
                e.status,
                e.target_name or e.target_type,
                e.target_id,
                e.room_id or "",
                e.ip,
            ]
        )
    data = buf.getvalue().encode("utf-8-sig")  # Excel recognises UTF-8 with the BOM
    return StreamingResponse(
        iter([data]), media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="activity.csv"'}
    )
