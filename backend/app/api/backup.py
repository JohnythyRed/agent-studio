"""Backups: create, download, upload, restore, automatic daily backups. Administrators only."""

import asyncio
import shutil
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import backup
from ..access import Principal
from ..db import SessionLocal, get_db
from ..engine.runner import manager, mark_interrupted_runs
from ..evals import eval_manager, mark_interrupted_evals
from ..knowledge.ingest import ingest_manager
from ..knowledge.sync import sync_manager
from ..mcp.client import mcp_manager
from ..models import KBDocument
from ..settings_store import set_setting
from .auth import current, require_auth

router = APIRouter(prefix="/api/backups", tags=["backup"], dependencies=[Depends(require_auth)])

_lock = asyncio.Lock()


class BackupIn(BaseModel):
    include_workspaces: bool = True
    # Includes the encryption key, encrypted with this password.
    password: str | None = Field(None, min_length=8, max_length=200)


class RestoreIn(BaseModel):
    password: str | None = Field(None, max_length=200)
    allow_key_mismatch: bool = False


class AutoIn(BaseModel):
    enabled: bool = False
    hour: int = Field(3, ge=0, le=23)
    keep: int = Field(7, ge=1, le=90)
    include_workspaces: bool = True
    timezone: str = "Europe/Prague"


def _admin(p: Principal) -> None:
    # A backup holds everything (all rooms, users, encrypted keys): only full administrators.
    if not p.is_admin:
        raise HTTPException(403, "Only administrators can manage backups")


def _busy() -> str | None:
    if any(not ctx.done for ctx in manager.active.values()):
        return "runs"
    if any(not t.done() for t in eval_manager._tasks.values()):
        return "evals"
    if any(not t.done() for t in sync_manager._running.values()):
        return "syncs"
    return None


@router.get("")
def list_backups(p: Principal = Depends(current), db: Session = Depends(get_db)):
    _admin(p)
    return {"items": backup.list_backups(), "auto": backup.auto_config(db), "dir": str(backup.backups_dir())}


@router.post("", status_code=201)
async def create(body: BackupIn, p: Principal = Depends(current)):
    _admin(p)
    async with _lock:
        try:
            return await asyncio.to_thread(
                backup.create_backup,
                include_workspaces=body.include_workspaces,
                password=body.password,
                created_by=p.username,
            )
        except (OSError, backup.BackupError) as exc:
            raise HTTPException(500, f"Backup failed: {exc}") from exc


@router.put("/auto")
def set_auto(body: AutoIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    _admin(p)
    from zoneinfo import ZoneInfo

    try:
        ZoneInfo(body.timezone)
    except (KeyError, ValueError) as exc:
        raise HTTPException(400, f"Unknown time zone '{body.timezone}'") from exc
    set_setting(db, "backup_auto", body.model_dump())
    return backup.auto_config(db)


@router.post("/upload", status_code=201)
async def upload(file: UploadFile, p: Principal = Depends(current)):
    _admin(p)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    target = backup.backups_dir() / f"agent-studio-{stamp}-uploaded.zip"
    part = target.with_suffix(".part")
    size = 0
    with part.open("wb") as out:
        while chunk := await file.read(1024 * 1024):
            size += len(chunk)
            if size > backup.MAX_UPLOAD_BYTES:
                out.close()
                part.unlink(missing_ok=True)
                raise HTTPException(400, "The file is too large")
            out.write(chunk)
    try:
        backup.read_manifest(part)
    except backup.BackupError as exc:
        part.unlink(missing_ok=True)
        raise HTTPException(400, str(exc)) from exc
    shutil.move(part, target)
    return backup.info(target)


@router.get("/{name}")
def download(name: str, p: Principal = Depends(current)):
    _admin(p)
    try:
        path = backup.backup_path(name)
    except backup.BackupError as exc:
        raise HTTPException(404, str(exc)) from exc
    return FileResponse(path, media_type="application/zip", filename=name)


@router.delete("/{name}", status_code=204)
def remove(name: str, p: Principal = Depends(current)):
    _admin(p)
    try:
        backup.backup_path(name).unlink()
    except backup.BackupError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/{name}/restore")
async def restore(name: str, body: RestoreIn, p: Principal = Depends(current)):
    _admin(p)
    try:
        path = backup.backup_path(name)
    except backup.BackupError as exc:
        raise HTTPException(404, str(exc)) from exc
    async with _lock:
        busy = _busy()
        if busy:
            raise HTTPException(409, f"Something is still running ({busy}) – wait for it or stop it first")
        await mcp_manager.shutdown()  # connections belong to the old configuration
        try:
            result = await asyncio.to_thread(
                backup.restore_backup,
                path,
                password=body.password,
                allow_key_mismatch=body.allow_key_mismatch,
                restored_by=p.username,
            )
        except backup.BackupError as exc:
            raise HTTPException(400, str(exc)) from exc
        # The snapshot may have caught work in progress.
        mark_interrupted_runs()
        mark_interrupted_evals()
        sync_manager.start_loop()
        with SessionLocal() as db:
            pending = db.scalars(select(KBDocument.id).where(KBDocument.status.in_(("pending", "processing")))).all()
        for doc_id in pending:
            ingest_manager.enqueue(doc_id)
    return result
