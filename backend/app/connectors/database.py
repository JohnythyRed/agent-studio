"""Database connectors: agents read data with SQL – never change it.

Read-only is enforced three times: the SQL must be a single reading statement (SELECT, WITH, SHOW,
DESCRIBE, EXPLAIN), the connection itself is read-only (SQLite opened with mode=ro, PostgreSQL
`default_transaction_read_only`, MySQL `SET SESSION TRANSACTION READ ONLY`), and every query has a
time limit and a row limit.
"""

import asyncio
import csv
import io
import re
import threading
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from ..config import get_settings
from .openapi import ConnectorError

DIALECTS = ("sqlite", "postgresql", "mysql")
DEFAULT_PORTS = {"postgresql": 5432, "mysql": 3306}
READING = ("select", "with", "show", "describe", "desc", "explain", "values", "table")
FORBIDDEN = re.compile(
    # Functions like REPLACE() stay allowed: a statement must start with a reading keyword anyway.
    r"\b(insert|update|delete|merge|upsert|create|alter|drop|truncate|grant|revoke|attach|detach|"
    r"vacuum|reindex|pragma|copy|outfile|dumpfile)\b",
    re.I,
)
MAX_ROWS = 1000
DEFAULT_ROWS = 200
CELL_CHARS = 200

_engines: dict[str, tuple[str, Engine]] = {}
_lock = threading.Lock()


def resolve_sqlite(path: str) -> Path:
    """A SQLite file inside the allowed sync folders (data/sync or AGENT_STUDIO_SYNC_ROOTS)."""
    from ..knowledge.sync import sync_roots

    roots = sync_roots()
    candidate = Path(path.strip()).expanduser()
    if not candidate.is_absolute():
        candidate = roots[0] / candidate
    candidate = candidate.resolve()
    if not any(r in candidate.parents for r in roots):
        raise ConnectorError(
            f"The database file must be inside an allowed folder ({', '.join(map(str, roots))}); "
            "see AGENT_STUDIO_SYNC_ROOTS"
        )
    if not candidate.is_file():
        raise ConnectorError(f"File '{candidate}' does not exist")
    if (
        candidate.name in ("agent_studio.db", "alpha.db")
        or candidate == (get_settings().data_dir / "agent_studio.db").resolve()
    ):
        raise ConnectorError("That is the app's own database")
    return candidate


def validate_config(config: dict[str, Any]) -> dict[str, Any]:
    dialect = config.get("dialect")
    if dialect not in DIALECTS:
        raise ConnectorError(f"Choose a database type ({', '.join(DIALECTS)})")
    out: dict[str, Any] = {
        "dialect": dialect,
        "max_rows": max(1, min(int(config.get("max_rows") or DEFAULT_ROWS), MAX_ROWS)),
        "timeout": max(1, min(int(config.get("timeout") or 30), 300)),
    }
    if dialect == "sqlite":
        resolve_sqlite(str(config.get("path") or ""))
        out["path"] = str(config["path"]).strip()
        return out
    host = str(config.get("host") or "").strip()
    if not host or not re.fullmatch(r"[\w.\-:\[\]]+", host):
        raise ConnectorError("Enter the database host")
    out.update(
        host=host,
        port=int(config.get("port") or DEFAULT_PORTS[dialect]),
        database=str(config.get("database") or "").strip(),
        user=str(config.get("user") or "").strip(),
    )
    if not out["database"]:
        raise ConnectorError("Enter the database name")
    return out


def _url(config: dict[str, Any], password: str) -> str:
    if config["dialect"] == "sqlite":
        return f"sqlite:///file:{resolve_sqlite(config['path'])}?mode=ro&uri=true"
    driver = {"postgresql": "postgresql+psycopg", "mysql": "mysql+pymysql"}[config["dialect"]]
    auth = quote_plus(config.get("user") or "")
    if password:
        auth += ":" + quote_plus(password)
    return f"{driver}://{auth}@{config['host']}:{config['port']}/{quote_plus(config['database'])}"


def engine_for(connector_id: str, config: dict[str, Any], password: str) -> Engine:
    key = repr(sorted(config.items())) + password
    with _lock:
        cached = _engines.get(connector_id)
        if cached and cached[0] == key:
            return cached[1]
        if cached:
            cached[1].dispose()
        timeout_ms = config["timeout"] * 1000
        connect_args: dict[str, Any] = {}
        if config["dialect"] == "postgresql":
            connect_args = {
                "options": f"-c default_transaction_read_only=on -c statement_timeout={timeout_ms}",
                "connect_timeout": 10,
            }
        elif config["dialect"] == "mysql":
            connect_args = {"connect_timeout": 10, "read_timeout": config["timeout"]}
        engine = create_engine(_url(config, password), connect_args=connect_args, pool_pre_ping=True, pool_size=2)
        if config["dialect"] == "mysql":

            @event.listens_for(engine, "connect")
            def _read_only(dbapi_conn, _record):
                cur = dbapi_conn.cursor()
                cur.execute("SET SESSION TRANSACTION READ ONLY")
                cur.execute(f"SET SESSION MAX_EXECUTION_TIME={timeout_ms}")
                cur.close()

        elif config["dialect"] == "sqlite":

            @event.listens_for(engine, "connect")
            def _sqlite_guard(dbapi_conn, _record):
                dbapi_conn.execute("PRAGMA query_only = ON")

        _engines[connector_id] = (key, engine)
        return engine


def forget(connector_id: str) -> None:
    with _lock:
        cached = _engines.pop(connector_id, None)
    if cached:
        cached[1].dispose()


def check_sql(sql: str) -> str:
    """The statement, if it is one reading statement; raises ConnectorError otherwise."""
    cleaned = re.sub(r"--[^\n]*|/\*.*?\*/", " ", sql, flags=re.S).strip()
    cleaned = cleaned.rstrip("; \n\t")
    if not cleaned:
        raise ConnectorError("Empty query")
    # Strings are blanked before looking for more statements and forbidden words.
    bare = re.sub(r"'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"|`[^`]*`", "''", cleaned)
    if ";" in bare:
        raise ConnectorError("Only one statement per query")
    first = bare.split(None, 1)[0].lower()
    if first not in READING:
        raise ConnectorError("Only reading queries are allowed (SELECT, WITH, SHOW, DESCRIBE, EXPLAIN)")
    if m := FORBIDDEN.search(bare):
        raise ConnectorError(f"'{m.group(1).upper()}' is not allowed – the connection is read-only")
    if re.search(r"\binto\b", bare, re.I):
        raise ConnectorError("SELECT … INTO is not allowed")
    return cleaned


def _cell(value: Any) -> str:
    text_value = "" if value is None else str(value)
    text_value = text_value.replace("\n", " ").replace("|", "\\|")
    return text_value if len(text_value) <= CELL_CHARS else text_value[:CELL_CHARS] + "…"


def _query(engine: Engine, sql: str, max_rows: int) -> tuple[list[str], list[tuple], bool]:
    with engine.connect() as conn:
        result = conn.execute(text(sql))
        if not result.returns_rows:
            return [], [], False
        columns = list(result.keys())
        rows = [tuple(r) for r in result.fetchmany(max_rows + 1)]
        conn.rollback()
    return columns, rows[:max_rows], len(rows) > max_rows


async def run_query(engine: Engine, config: dict[str, Any], sql: str, max_rows: int | None = None):
    statement = check_sql(sql)
    limit = max(1, min(int(max_rows or config["max_rows"]), config["max_rows"]))
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(_query, engine, statement, limit), timeout=config["timeout"] + 5
        )
    except TimeoutError as exc:
        raise ConnectorError(f"The query took longer than {config['timeout']} s") from exc
    except SQLAlchemyError as exc:
        raise ConnectorError(f"Database error: {str(getattr(exc, 'orig', exc)).strip()[:600]}") from exc


def as_markdown(columns: list[str], rows: list[tuple], truncated: bool) -> str:
    if not columns:
        return "The query returned no rows."
    head = "| " + " | ".join(_cell(c) for c in columns) + " |"
    sep = "|" + "---|" * len(columns)
    body = ["| " + " | ".join(_cell(v) for v in row) + " |" for row in rows]
    note = f"\n\n{len(rows)} rows" + (" (more exist – refine the query or ask for fewer columns)" if truncated else "")
    return "\n".join([head, sep, *body]) + note


def as_csv(columns: list[str], rows: list[tuple]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(columns)
    writer.writerows(["" if v is None else v for v in row] for row in rows)
    return buf.getvalue()


def _schema(engine: Engine, table: str | None) -> str:
    insp = inspect(engine)
    tables = insp.get_table_names()
    views = insp.get_view_names()
    if table:
        if table not in tables and table not in views:
            raise ConnectorError(f"Unknown table '{table}'. Tables: {', '.join(tables[:100])}")
        cols = insp.get_columns(table)
        lines = [f"- {c['name']}: {c['type']}{'' if c.get('nullable', True) else ' NOT NULL'}" for c in cols]
        pk = insp.get_pk_constraint(table).get("constrained_columns") or []
        fks = [
            f"- {', '.join(fk['constrained_columns'])} → {fk['referred_table']}({', '.join(fk['referred_columns'])})"
            for fk in insp.get_foreign_keys(table)
        ]
        out = f"Table {table}\n" + "\n".join(lines)
        if pk:
            out += f"\nPrimary key: {', '.join(pk)}"
        if fks:
            out += "\nForeign keys:\n" + "\n".join(fks)
        return out
    parts = []
    for name in tables[:200]:
        cols = ", ".join(f"{c['name']} {c['type']}" for c in insp.get_columns(name)[:40])
        parts.append(f"- {name}({cols})")
    if views:
        parts.append("Views: " + ", ".join(views[:100]))
    return "Tables:\n" + "\n".join(parts) if parts else "The database has no tables."


async def schema(engine: Engine, table: str | None = None) -> str:
    try:
        return await asyncio.wait_for(asyncio.to_thread(_schema, engine, table), timeout=60)
    except TimeoutError as exc:
        raise ConnectorError("Reading the schema took too long") from exc
    except SQLAlchemyError as exc:
        raise ConnectorError(f"Database error: {str(getattr(exc, 'orig', exc)).strip()[:600]}") from exc
