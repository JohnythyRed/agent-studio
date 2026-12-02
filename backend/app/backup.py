"""Backups of the whole app and restoring them.

A backup is a ZIP in data/backups/: a consistent snapshot of the SQLite database (users, rooms,
agents, conversations, encrypted API keys, …), knowledge base files, saved templates and – optionally
– the room workspaces. The encryption key (data/secret.key) is only included when you give a
password: it is then stored encrypted with a key derived from that password (scrypt), because
without it the stored API keys cannot be decrypted.

Restoring replaces the current data (after an automatic safety backup) and migrates the restored
database to the current schema.
"""

import base64
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import sqlite3
import tempfile
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from cryptography.fernet import Fernet, InvalidToken

from . import security
from .config import get_settings
from .db import SessionLocal, reset_engine, run_migrations
from .settings_store import get_setting, set_setting

log = logging.getLogger(__name__)

FORMAT = "agent-studio.backup"
VERSION = 1
FOLDERS = ("kb", "templates")  # always; "workspaces" optionally
NAME_RE = re.compile(r"^[\w.-]{1,120}\.zip$")
MAX_UPLOAD_BYTES = 20 * 1024**3
AUTO_DEFAULTS = {"enabled": False, "hour": 3, "keep": 7, "include_workspaces": True, "timezone": "Europe/Prague"}


class BackupError(Exception):
    pass


def backups_dir() -> Path:
    path = get_settings().data_dir / "backups"
    path.mkdir(parents=True, exist_ok=True)
    return path


def backup_path(name: str) -> Path:
    if not NAME_RE.match(name):
        raise BackupError("Invalid backup name")
    path = backups_dir() / name
    if not path.is_file():
        raise BackupError("Backup not found")
    return path


def key_fingerprint(key: str) -> str:
    return hashlib.sha256(b"fingerprint:" + key.encode()).hexdigest()[:16]


def _password_fernet(password: str, salt: bytes) -> Fernet:
    raw = hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024 * 1024, dklen=32)
    return Fernet(base64.urlsafe_b64encode(raw))


def encrypt_key(key: str, password: str) -> str:
    salt = secrets.token_bytes(16)
    token = _password_fernet(password, salt).encrypt(key.encode()).decode()
    return json.dumps({"kdf": "scrypt", "salt": base64.b64encode(salt).decode(), "token": token})


def decrypt_key(blob: str, password: str) -> str:
    data = json.loads(blob)
    try:
        return _password_fernet(password, base64.b64decode(data["salt"])).decrypt(data["token"].encode()).decode()
    except InvalidToken as exc:
        raise BackupError("Wrong password for the encryption key in the backup") from exc


def _db_path() -> Path:
    return get_settings().data_dir / "agent_studio.db"


def _revision(db_file: Path) -> str | None:
    conn = sqlite3.connect(db_file)
    try:
        row = conn.execute("SELECT version_num FROM alembic_version").fetchone()
        return row[0] if row else None
    except sqlite3.Error:
        return None
    finally:
        conn.close()


def _counts(db_file: Path) -> dict[str, int]:
    conn = sqlite3.connect(db_file)
    out = {}
    try:
        for table in ("users", "rooms", "agents", "conversations", "runs", "knowledge_bases", "kb_documents"):
            try:
                out[table] = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # noqa: S608 – fixed names
            except sqlite3.Error:
                pass
    finally:
        conn.close()
    return out


def _add_folder(z: zipfile.ZipFile, root: Path, arcname: str) -> int:
    count = 0
    if not root.is_dir():
        return 0
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        z.write(path, f"{arcname}/{path.relative_to(root).as_posix()}")
        count += 1
    return count


def create_backup(
    *, include_workspaces: bool = True, password: str | None = None, created_by: str = "", kind: str = "manual"
) -> dict[str, Any]:
    """Writes a backup ZIP; returns its info."""
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    name = f"agent-studio-{stamp}{'' if kind == 'manual' else '-' + kind}.zip"
    folder = backups_dir()
    final = folder / name
    n = 1
    while final.exists():
        n += 1
        final = folder / name.replace(".zip", f"-{n}.zip")
    part = folder / f".{final.name}.part"
    snapshot = Path(tempfile.mkstemp(dir=folder, suffix=".db")[1])
    try:
        # SQLite's online backup: consistent even while the app writes.
        src, dst = sqlite3.connect(_db_path()), sqlite3.connect(snapshot)
        with dst:
            src.backup(dst)
        src.close()
        dst.close()
        key = security._master_key()
        manifest: dict[str, Any] = {
            "format": FORMAT,
            "version": VERSION,
            "created_at": datetime.now(UTC).isoformat(),
            "created_by": created_by,
            "kind": kind,
            "revision": _revision(snapshot),
            "key_fingerprint": key_fingerprint(key),
            "has_key": bool(password),
            "include_workspaces": include_workspaces,
            "counts": _counts(snapshot),
            "files": {},
        }
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
            z.write(snapshot, "agent_studio.db")
            for sub in (*FOLDERS, *(["workspaces"] if include_workspaces else [])):
                manifest["files"][sub] = _add_folder(z, _folder(sub), sub)
            if password:
                z.writestr("secret.key.enc", encrypt_key(key, password))
            z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        part.rename(final)
    finally:
        snapshot.unlink(missing_ok=True)
        part.unlink(missing_ok=True)
    return info(final)


def _folder(sub: str) -> Path:
    """Where a backed-up folder lives for the current building (workspaces sit in data/workspaces/<id>)."""
    settings = get_settings()
    return settings.workspaces_dir if sub == "workspaces" else settings.data_dir / sub


def read_manifest(path: Path) -> dict[str, Any]:
    try:
        with zipfile.ZipFile(path) as z:
            manifest = json.loads(z.read("manifest.json"))
    except (zipfile.BadZipFile, KeyError, ValueError) as exc:
        raise BackupError("Not an Agent Studio backup") from exc
    if manifest.get("format") != FORMAT:
        raise BackupError("Not an Agent Studio backup")
    if int(manifest.get("version", 0)) > VERSION:
        raise BackupError("The backup was made by a newer version of Agent Studio")
    return manifest


def info(path: Path) -> dict[str, Any]:
    manifest = read_manifest(path)
    current = key_fingerprint(security._master_key())
    return {
        "name": path.name,
        "size": path.stat().st_size,
        "created_at": manifest.get("created_at"),
        "created_by": manifest.get("created_by", ""),
        "kind": manifest.get("kind", "manual"),
        "has_key": bool(manifest.get("has_key")),
        "same_key": manifest.get("key_fingerprint") == current,
        "include_workspaces": bool(manifest.get("include_workspaces")),
        "counts": manifest.get("counts", {}),
        "revision": manifest.get("revision"),
    }


def list_backups() -> list[dict[str, Any]]:
    out = []
    for path in backups_dir().glob("*.zip"):
        try:
            out.append(info(path))
        except BackupError:
            continue
    return sorted(out, key=lambda b: b["created_at"] or "", reverse=True)


def known_revisions() -> set[str]:
    versions = Path(__file__).resolve().parents[1] / "migrations" / "versions"
    revs = set()
    for f in versions.glob("*.py"):
        m = re.search(r"^revision: str = ['\"]([^'\"]+)['\"]", f.read_text(), re.M)
        if m:
            revs.add(m.group(1))
    return revs


def _safe_members(z: zipfile.ZipFile) -> None:
    for member in z.namelist():
        p = Path(member)
        if p.is_absolute() or ".." in p.parts:
            raise BackupError(f"Unsafe path in the backup: {member}")


def restore_backup(
    path: Path, *, password: str | None = None, allow_key_mismatch: bool = False, restored_by: str = ""
) -> dict[str, Any]:
    """Replaces the app's data with the backup. The caller makes sure nothing is running."""
    manifest = read_manifest(path)
    settings = get_settings()
    data_dir = settings.data_dir
    revision = manifest.get("revision")
    if revision and revision not in known_revisions():
        raise BackupError("The backup's database is newer than this version of Agent Studio – update the app first")
    current_key = security._master_key()
    new_key: str | None = None
    with zipfile.ZipFile(path) as z:
        _safe_members(z)
        names = set(z.namelist())
        if "agent_studio.db" not in names:
            raise BackupError("The backup contains no database")
        if manifest.get("key_fingerprint") != key_fingerprint(current_key):
            if manifest.get("has_key"):
                if not password:
                    raise BackupError("The backup has its own encryption key – enter the backup password")
                new_key = decrypt_key(z.read("secret.key.enc").decode(), password)
                if settings.secret_key.strip():
                    raise BackupError(
                        "The encryption key is set by AGENT_STUDIO_SECRET_KEY – set it to the backup's key instead"
                    )
            elif not allow_key_mismatch:
                raise BackupError(
                    "The backup was made with a different encryption key and does not contain it: stored API keys "
                    "and MCP secrets would not decrypt. Confirm to restore anyway."
                )

        safety = create_backup(include_workspaces=True, created_by=restored_by, kind="pre-restore")
        work = Path(tempfile.mkdtemp(dir=data_dir, prefix=".restore-"))
        try:
            z.extract("agent_studio.db", work)
            conn = sqlite3.connect(work / "agent_studio.db")
            ok = conn.execute("PRAGMA integrity_check").fetchone()[0]
            conn.close()
            if ok != "ok":
                raise BackupError(f"The database in the backup is damaged: {ok}")
            folders = [f for f in (*FOLDERS, "workspaces") if f in manifest.get("files", {})]
            for sub in folders:
                prefix = f"{sub}/"
                for member in names:
                    if member.startswith(prefix) and not member.endswith("/"):
                        z.extract(member, work)

            # From here on the live data is replaced.
            reset_engine(settings.database_url)
            db_file = _db_path()
            for suffix in ("-wal", "-shm"):
                Path(f"{db_file}{suffix}").unlink(missing_ok=True)
            shutil.move(work / "agent_studio.db", db_file)
            for sub in folders:
                target = _folder(sub)
                old = work / f"old-{sub}"
                if target.exists():
                    shutil.move(target, old)
                incoming = work / sub
                if incoming.exists():
                    shutil.move(incoming, target)
                else:
                    target.mkdir(parents=True, exist_ok=True)
            if new_key:
                key_file = data_dir / "secret.key"
                key_file.write_text(new_key)
                os.chmod(key_file, 0o600)
                security.forget_keys()
        finally:
            shutil.rmtree(work, ignore_errors=True)
    run_migrations()
    return {"restored": path.name, "safety_backup": safety["name"], "key_replaced": bool(new_key), **info(path)}


# --- automatic backups -------------------------------------------------------------------------


def auto_config(db) -> dict[str, Any]:
    return {**AUTO_DEFAULTS, **(get_setting(db, "backup_auto") or {})}


def prune_auto(keep: int) -> None:
    autos = sorted(backups_dir().glob("agent-studio-*-auto*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in autos[max(keep, 1) :]:
        old.unlink(missing_ok=True)


def maybe_auto_backup(now: datetime | None = None) -> str | None:
    """Called by the scheduler loop: makes the daily backup once its hour has come."""
    now = now or datetime.now(UTC)
    with SessionLocal() as db:
        cfg = auto_config(db)
        if not cfg["enabled"]:
            return None
        try:
            zone = ZoneInfo(cfg["timezone"])
        except (KeyError, ValueError):
            zone = ZoneInfo("UTC")
        local = now.astimezone(zone)
        due = local.replace(hour=int(cfg["hour"]) % 24, minute=0, second=0, microsecond=0)
        if local < due:
            due -= timedelta(days=1)
        last = get_setting(db, "backup_auto_last")
        if last and datetime.fromisoformat(last) >= due.astimezone(UTC):
            return None
        set_setting(db, "backup_auto_last", now.isoformat())
    try:
        made = create_backup(include_workspaces=bool(cfg["include_workspaces"]), created_by="auto", kind="auto")
    except (OSError, sqlite3.Error, BackupError) as exc:
        log.error("Automatic backup failed: %s", exc)
        return None
    prune_auto(int(cfg["keep"]))
    return made["name"]
