"""Database engine, session factory and migrations."""

import unicodedata
from collections.abc import Iterator
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import get_settings


def fold(text: str | None) -> str:
    if not text:
        return ""
    return "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c))


class Base(DeclarativeBase):
    pass


# One engine per building database (keyed by URL); the building comes from buildings.current().
_engines: dict[str, tuple[object, sessionmaker[Session]]] = {}


def _make_engine(url: str):
    engine = create_engine(url, connect_args={"check_same_thread": False, "timeout": 30})

    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _record):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()
        # fold(text): lowercase without diacritics, for searching Czech text with or without háčky.
        dbapi_conn.create_function("fold", 1, fold, deterministic=True)
        _load_vector_extension(dbapi_conn)

    return engine, sessionmaker(bind=engine, expire_on_commit=False)


def get_engine():
    url = get_settings().database_url
    entry = _engines.get(url)
    if entry is None:
        entry = _engines[url] = _make_engine(url)
    return entry[0]


# Whether sqlite-vec could be loaded; vector search falls back to numpy otherwise.
VECTOR_EXTENSION = False


def _load_vector_extension(dbapi_conn) -> None:
    global VECTOR_EXTENSION
    try:
        import sqlite_vec

        dbapi_conn.enable_load_extension(True)
        sqlite_vec.load(dbapi_conn)
        dbapi_conn.enable_load_extension(False)
        VECTOR_EXTENSION = True
    except (ImportError, AttributeError, Exception):  # Python builds without extension support
        VECTOR_EXTENSION = False


def SessionLocal() -> Session:
    """A session on the current building's database."""
    get_engine()
    return _engines[get_settings().database_url][1]()


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def run_migrations() -> None:
    """Bring the database schema up to date (alembic upgrade head)."""
    from alembic import command
    from alembic.config import Config

    backend_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "migrations"))
    cfg.set_main_option("sqlalchemy.url", get_settings().database_url)
    command.upgrade(cfg, "head")


def reset_engine(url: str | None = None) -> None:
    """Drop cached engines – all of them, or the one of a database (restore, deleting a building)."""
    for key in [url] if url else list(_engines):
        entry = _engines.pop(key, None)
        if entry is not None:
            entry[0].dispose()
