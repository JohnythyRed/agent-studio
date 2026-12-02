"""Room records (records.py): browse the tables agents keep, change a row's status or data, delete rows.
Reading needs 'use' on the room (like its files), changing needs 'edit'."""

import csv
import io
import json
import tempfile
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import delete as sql_delete
from sqlalchemy.orm import Session

from .. import records
from ..access import Principal
from ..db import get_db
from ..documents import to_pdf
from ..models import RoomRecord
from .auth import current, require_auth
from .guards import room_for

router = APIRouter(prefix="/api/rooms/{room_id}/records", tags=["records"], dependencies=[Depends(require_auth)])


class RecordIn(BaseModel):
    status: str | None = Field(None, max_length=60)
    data: dict[str, Any] | None = None


def _row(db: Session, room_id: str, record_id: int) -> RoomRecord:
    row = db.get(RoomRecord, record_id)
    if row is None or row.room_id != room_id:
        raise HTTPException(404, "Record not found")
    return row


@router.get("")
def list_tables(room_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    room_for(db, p, room_id, "use")
    room_id = records.owner(db, room_id)
    return records.tables(db, room_id)


@router.get("/{table}")
def list_rows(
    room_id: str,
    table: str,
    status: str | None = None,
    q: str = "",
    limit: int = Query(200, ge=1, le=500),
    offset: int = Query(0, ge=0),
    p: Principal = Depends(current),
    db: Session = Depends(get_db),
):
    room_for(db, p, room_id, "use")
    room_id = records.owner(db, room_id)
    try:
        total, rows = records.query(
            db, room_id, table, status=[status] if status is not None else None, text=q, limit=limit, offset=offset
        )
    except records.RecordError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"total": total, "items": [records.as_dict(r) for r in rows]}


@router.get("/{table}/export.csv")
def export_csv(room_id: str, table: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    room_for(db, p, room_id, "use")
    room_id = records.owner(db, room_id)
    try:
        _, rows = records.query(db, room_id, table, limit=500)
        rows = list(reversed(rows))
    except records.RecordError as exc:
        raise HTTPException(400, str(exc)) from exc
    fields: list[str] = []
    for r in rows:
        fields.extend(k for k in (r.data or {}) if k not in fields)
    buf = io.StringIO()
    out = csv.writer(buf)
    out.writerow(["number", "key", "status", "created_at", *fields])
    for r in rows:
        values = [(r.data or {}).get(f, "") for f in fields]
        cells = [v if isinstance(v, str) else json.dumps(v, ensure_ascii=False) for v in values]
        out.writerow([r.number, r.key, r.status, r.created_at.isoformat(timespec="seconds"), *cells])
    name = records.check_table(table)
    return Response(
        "﻿" + buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}.csv"'},
    )


@router.get("/{table}/export.pdf")
def export_pdf(room_id: str, table: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    room = room_for(db, p, room_id, "use")
    room_id = records.owner(db, room_id)
    try:
        _, rows = records.query(db, room_id, table, limit=500)
        name = records.check_table(table)
    except records.RecordError as exc:
        raise HTTPException(400, str(exc)) from exc
    parts = [f"# {name}", f"{room.name} · {len(rows)} rows"]
    for r in reversed(rows):
        parts.append(f"## #{r.number} {r.key}" + (f" [{r.status}]" if r.status else ""))
        for k, v in (r.data or {}).items():
            text = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
            parts.append(f"- **{k}**: {text}")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / f"{name}.pdf"
        to_pdf("\n\n".join(parts), path, name)
        data = path.read_bytes()
    return Response(
        data, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{name}.pdf"'}
    )


@router.put("/{table}/{record_id}")
def update_row(
    room_id: str, table: str, record_id: int, body: RecordIn, p: Principal = Depends(current), db=Depends(get_db)
):
    room_for(db, p, room_id, "edit")
    room_id = records.owner(db, room_id)
    row = _row(db, room_id, record_id)
    if body.status is not None:
        row.status = " ".join(body.status.split())
    if body.data is not None:
        if len(json.dumps(body.data, ensure_ascii=False)) > records.MAX_DATA:
            raise HTTPException(400, "The data is too long")
        row.data = body.data
    db.commit()
    return records.as_dict(row)


@router.delete("/{table}/{record_id}", status_code=204)
def delete_row(room_id: str, table: str, record_id: int, p: Principal = Depends(current), db=Depends(get_db)):
    room_for(db, p, room_id, "edit")
    room_id = records.owner(db, room_id)
    db.delete(_row(db, room_id, record_id))
    db.commit()


@router.delete("/{table}", status_code=204)
def delete_table(room_id: str, table: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    room_for(db, p, room_id, "edit")
    room_id = records.owner(db, room_id)
    try:
        name = records.check_table(table)
    except records.RecordError as exc:
        raise HTTPException(400, str(exc)) from exc
    db.execute(sql_delete(RoomRecord).where(RoomRecord.room_id == room_id, RoomRecord.table_name == name))
    db.commit()
