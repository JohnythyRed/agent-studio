"""The tester's own storage: SQLite file in the data dir (settings, test runs, results)."""

import json
import os
import sqlite3
import threading
import uuid
from datetime import UTC, datetime
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from .config import data_dir

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    target TEXT NOT NULL,
    user TEXT NOT NULL DEFAULT '',
    groups TEXT NOT NULL,
    status TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    summary TEXT NOT NULL DEFAULT '{}',
    app_version TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    scenario TEXT NOT NULL,
    grp TEXT NOT NULL,
    status TEXT NOT NULL,
    message TEXT NOT NULL DEFAULT '',
    duration REAL NOT NULL DEFAULT 0,
    log TEXT NOT NULL DEFAULT '[]',
    requests TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS ix_results_run ON results(run_id);
"""

_lock = threading.Lock()


def now() -> str:
    return datetime.now(UTC).isoformat()


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(data_dir() / "tester.db", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init() -> None:
    with _lock, _conn() as c:
        c.executescript(SCHEMA)


# --- the API key: encrypted at rest with a local key -------------------------------------------


def _fernet() -> Fernet:
    key_file = data_dir() / "tester.key"
    if not key_file.exists():
        key_file.write_bytes(Fernet.generate_key())
        os.chmod(key_file, 0o600)
    return Fernet(key_file.read_bytes().strip())


def get_setting(key: str, default: Any = None) -> Any:
    with _lock, _conn() as c:
        row = c.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return json.loads(row["value"]) if row else default


def set_setting(key: str, value: Any) -> None:
    with _lock, _conn() as c:
        c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, json.dumps(value)))


def save_token(token: str | None) -> None:
    set_setting("token", _fernet().encrypt(token.encode()).decode() if token else None)


def load_token() -> str | None:
    value = get_setting("token")
    if not value:
        return None
    try:
        return _fernet().decrypt(value.encode()).decode()
    except InvalidToken:
        return None


# --- runs and results ----------------------------------------------------------------------------


def create_run(target: str, user: str, groups: list[str], scenarios: list[tuple[str, str]]) -> str:
    run_id = uuid.uuid4().hex[:12]
    with _lock, _conn() as c:
        c.execute(
            "INSERT INTO runs (id, target, user, groups, status, started_at) VALUES (?, ?, ?, ?, 'running', ?)",
            (run_id, target, user, json.dumps(groups), now()),
        )
        c.executemany(
            "INSERT INTO results (run_id, position, scenario, grp, status) VALUES (?, ?, ?, ?, 'pending')",
            [(run_id, i, sid, grp) for i, (sid, grp) in enumerate(scenarios)],
        )
    return run_id


def update_result(run_id: str, scenario: str, **fields: Any) -> None:
    for key in ("log", "requests"):
        if key in fields:
            fields[key] = json.dumps(fields[key], ensure_ascii=False, default=str)
    sets = ", ".join(f"{k} = ?" for k in fields)
    with _lock, _conn() as c:
        c.execute(
            f"UPDATE results SET {sets} WHERE run_id = ? AND scenario = ?",  # noqa: S608 – fixed column names
            (*fields.values(), run_id, scenario),
        )


def finish_run(run_id: str, status: str, summary: dict[str, Any], app_version: str = "") -> None:
    with _lock, _conn() as c:
        c.execute(
            "UPDATE runs SET status = ?, finished_at = ?, summary = ?, app_version = ? WHERE id = ?",
            (status, now(), json.dumps(summary), app_version, run_id),
        )


def _run_row(row: sqlite3.Row) -> dict[str, Any]:
    return {**dict(row), "groups": json.loads(row["groups"]), "summary": json.loads(row["summary"])}


def list_runs(limit: int = 50) -> list[dict[str, Any]]:
    with _lock, _conn() as c:
        rows = c.execute("SELECT * FROM runs ORDER BY started_at DESC LIMIT ?", (limit,)).fetchall()
    return [_run_row(r) for r in rows]


def get_run(run_id: str) -> dict[str, Any] | None:
    with _lock, _conn() as c:
        row = c.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            return None
        results = c.execute("SELECT * FROM results WHERE run_id = ? ORDER BY position", (run_id,)).fetchall()
    out = _run_row(row)
    out["results"] = [
        {**dict(r), "group": r["grp"], "log": json.loads(r["log"]), "requests": json.loads(r["requests"])}
        for r in results
    ]
    for r in out["results"]:
        r.pop("grp", None)
    return out


def delete_run(run_id: str) -> None:
    with _lock, _conn() as c:
        c.execute("DELETE FROM runs WHERE id = ?", (run_id,))


def mark_interrupted() -> None:
    with _lock, _conn() as c:
        c.execute("UPDATE runs SET status = 'interrupted', finished_at = ? WHERE status = 'running'", (now(),))
        c.execute(
            "UPDATE results SET status = 'skipped', message = 'Interrupted' WHERE status IN ('pending', 'running')"
        )
