"""The alpha database (data/alpha.db): buildings, accounts and the alpha activity log.

Everything else lives in the database of a building (db.py). An account is one login for all
buildings; inside a building the user row has the same id as the account and carries the role there.
"""

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, Integer, String, Text, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker
from sqlalchemy.types import TypeDecorator

from .config import get_settings


def new_id() -> str:
    return uuid.uuid4().hex


def utcnow() -> datetime:
    return datetime.now(UTC)


class UtcDateTime(TypeDecorator):
    """Timezone-aware UTC timestamps (SQLite drops the zone)."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if isinstance(value, datetime) and value.tzinfo is not None:
            value = value.astimezone(UTC)
        return value

    def process_result_value(self, value, dialect):
        if isinstance(value, datetime) and value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value


class AlphaBase(DeclarativeBase):
    pass


class BuildingRow(AlphaBase):
    """A building: a complete, separate Agent Studio (own database and files)."""

    __tablename__ = "buildings"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    # In addresses: /b/<slug>/…
    slug: Mapped[str] = mapped_column(String(60), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    # Data folder relative to the data root: "" = the root itself (the original installation).
    path: Mapped[str] = mapped_column(String(300), default="")
    # active | archived (archived: only alpha administrators may enter)
    status: Mapped[str] = mapped_column(String(20), default="active")
    # regular | training (a user's practice building, deleted when it expires)
    kind: Mapped[str] = mapped_column(String(20), default="regular")
    # Trusted buildings may do server-level things: stdio MCP servers, the local network, code outside the
    # sandbox, the sandbox with internet, extra sync folders. Only the alpha administrator changes it.
    trusted: Mapped[bool] = mapped_column(Boolean, default=False)
    owner_account_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    # {"max_users", "max_rooms", "monthly_cost_usd", "max_storage_mb"} – null = no limit
    limits: Mapped[dict] = mapped_column(JSON, default=dict)
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)


class TrainingAccess(AlphaBase):
    """An account's practice building: whether it may have one and until when (training.py)."""

    __tablename__ = "training_access"

    account_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    # granted | revoked
    status: Mapped[str] = mapped_column(String(20), default="granted")
    # Days from the first entry; None = the alpha default.
    days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    first_login_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    # Set at the first entry (first_login_at + days); the alpha administrator may move it.
    expires_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    building_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow, onupdate=utcnow)


class Account(AlphaBase):
    """One login for all buildings. Memberships are the user rows (same id) in the buildings."""

    __tablename__ = "accounts"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    username: Mapped[str] = mapped_column(String(100), unique=True)
    display_name: Mapped[str] = mapped_column(String(200), default="")
    password_hash: Mapped[str] = mapped_column(String(300))
    language: Mapped[str] = mapped_column(String(5), default="cs")
    # The look of the app (api/ui_prefs.py THEMES), the same in every building.
    theme: Mapped[str] = mapped_column(String(20), default="auto")
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False)
    # Bumped on password change / deactivation: ends all sessions.
    session_version: Mapped[int] = mapped_column(Integer, default=1)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    # The alpha administrator: manages buildings and may enter all of them (recorded).
    is_alpha: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)


class AlphaAudit(AlphaBase):
    """What alpha administrators did (buildings, accounts) and when they entered a building."""

    __tablename__ = "alpha_audit"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow, index=True)
    account_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    username: Mapped[str] = mapped_column(String(100), default="")
    action: Mapped[str] = mapped_column(String(100))
    building_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    target: Mapped[str] = mapped_column(String(300), default="")
    details: Mapped[dict] = mapped_column(JSON, default=dict)


class CatalogItem(AlphaBase):
    """Shared catalog (catalog.py): a template, prompt or custom tool published by an alpha administrator.

    Buildings copy items into themselves; the copy is independent (no secrets are ever stored here)."""

    __tablename__ = "catalog_items"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    # template | prompt | custom_tool
    kind: Mapped[str] = mapped_column(String(20), index=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    version: Mapped[int] = mapped_column(Integer, default=1)
    source_building_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    source_building_name: Mapped[str] = mapped_column(String(200), default="")
    published_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    published_by_name: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow, onupdate=utcnow)


class AlphaSetting(AlphaBase):
    __tablename__ = "alpha_settings"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[Any] = mapped_column(JSON)


_engine = None
_Session: sessionmaker[Session] | None = None


def engine():
    global _engine, _Session
    if _engine is None:
        _engine = create_engine(get_settings().alpha_url, connect_args={"check_same_thread": False, "timeout": 30})

        @event.listens_for(_engine, "connect")
        def _pragmas(dbapi_conn, _record):
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.close()

        _Session = sessionmaker(bind=_engine, expire_on_commit=False)
    return _engine


def AlphaSession() -> Session:
    engine()
    assert _Session is not None
    return _Session()


def get_alpha_db() -> Iterator[Session]:
    db = AlphaSession()
    try:
        yield db
    finally:
        db.close()


def run_alpha_migrations() -> None:
    from alembic import command
    from alembic.config import Config

    backend_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "migrations_alpha"))
    cfg.set_main_option("sqlalchemy.url", get_settings().alpha_url)
    command.upgrade(cfg, "head")


def reset_alpha_engine() -> None:
    global _engine, _Session
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _Session = None


def record(
    action: str,
    account: Account | None = None,
    building_id: str | None = None,
    target: str = "",
    **details: Any,
) -> None:
    with AlphaSession() as db:
        db.add(
            AlphaAudit(
                action=action,
                account_id=account.id if account else None,
                username=account.username if account else "",
                building_id=building_id,
                target=target[:300],
                details=details,
            )
        )
        db.commit()


def get_alpha_setting(key: str, default: Any = None) -> Any:
    with AlphaSession() as db:
        row = db.get(AlphaSetting, key)
        return row.value if row is not None else default


def set_alpha_setting(key: str, value: Any) -> None:
    with AlphaSession() as db:
        row = db.get(AlphaSetting, key)
        if row is None:
            db.add(AlphaSetting(key=key, value=value))
        else:
            row.value = value
        db.commit()
