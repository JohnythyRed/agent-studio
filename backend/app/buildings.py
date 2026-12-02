"""Buildings: separate Agent Studios inside one installation.

Every request and background task works inside one building (a ContextVar): db.SessionLocal() opens that
building's database and get_settings().data_dir / workspaces_dir point to its files. The routing middleware
(BuildingMiddleware) picks the building from the address (/b/<slug>/…); requests without it go to the main
building (the original installation), so old links and API clients keep working.
"""

import contextlib
import re
import threading
from collections.abc import Iterator
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select

SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,58}[a-z0-9])?$")
MAIN_SLUG = "hlavni"


@dataclass(frozen=True)
class Building:
    id: str
    slug: str
    name: str
    path: str = ""
    status: str = "active"
    kind: str = "regular"
    trusted: bool = False
    owner_account_id: str | None = None
    expires_at: datetime | None = None
    limits: dict[str, Any] = field(default_factory=dict, hash=False, compare=False)

    def data_dir(self, root: Path) -> Path:
        path = root / self.path if self.path else root
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def prefix(self) -> str:
        """Address prefix of the building's UI and API."""
        return f"/b/{self.slug}"

    @property
    def api_prefix(self) -> str:
        """Prefix for addresses registered elsewhere (OAuth): the main building keeps its old ones."""
        return "" if self.is_main else self.prefix

    @property
    def is_main(self) -> bool:
        return self.path == ""


_current: ContextVar[Building | None] = ContextVar("building", default=None)
_lock = threading.Lock()
_cache: dict[str, Building] = {}  # by id
_loaded = False


def _from_row(row) -> Building:
    return Building(
        id=row.id,
        slug=row.slug,
        name=row.name,
        path=row.path or "",
        status=row.status,
        kind=row.kind,
        trusted=bool(row.trusted),
        owner_account_id=row.owner_account_id,
        expires_at=row.expires_at,
        limits=dict(row.limits or {}),
    )


def refresh() -> None:
    """Reload the registry from the alpha database (after creating, renaming or deleting a building)."""
    global _loaded
    from .alpha_db import AlphaSession, BuildingRow

    with AlphaSession() as db:
        rows = db.scalars(select(BuildingRow).order_by(BuildingRow.position, BuildingRow.created_at)).all()
    with _lock:
        _cache.clear()
        _cache.update({r.id: _from_row(r) for r in rows})
        _loaded = True


def _ensure() -> None:
    if not _loaded:
        refresh()


def all_buildings(include_archived: bool = True) -> list[Building]:
    _ensure()
    return [b for b in _cache.values() if include_archived or b.status == "active"]


def by_slug(slug: str) -> Building | None:
    _ensure()
    return next((b for b in _cache.values() if b.slug == slug), None)


def by_id(building_id: str) -> Building | None:
    _ensure()
    return _cache.get(building_id)


def main() -> Building:
    _ensure()
    found = next((b for b in _cache.values() if b.is_main), None)
    if found is None:
        raise RuntimeError("The main building is missing – the alpha database was not initialised")
    return found


def current() -> Building:
    """The building of the running request or task (the main building when none was chosen)."""
    return _current.get() or main()


def explicit() -> Building | None:
    return _current.get()


@contextlib.contextmanager
def use(building: Building) -> Iterator[Building]:
    token = _current.set(building)
    try:
        yield building
    finally:
        _current.reset(token)


def slugify(text: str) -> str:
    import unicodedata

    plain = "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c))
    slug = re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:60].strip("-")
    return slug or "budova"


# --- routing --------------------------------------------------------------------------------------------

# Endpoints that are not inside a building: login and account, the alpha area.
GLOBAL_PREFIXES = ("/api/auth/", "/api/account", "/api/alpha", "/api/health", "/api/buildings")


class BuildingMiddleware:
    """/b/<slug>/… → that building (the prefix is stripped); everything else → the main building."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        path: str = scope["path"]
        building = None
        if path.startswith("/b/"):
            slug, _, rest = path[3:].partition("/")
            building = by_slug(slug)
            if building is None:
                if rest.startswith("api/"):
                    return await _not_found(send)
                building = main()  # unknown building in a UI address: the app shows its own page
            if rest.startswith("api/") or rest.startswith("hooks/"):
                scope = dict(scope)
                scope["path"] = "/" + rest
                raw = scope.get("raw_path")
                if raw:
                    scope["raw_path"] = b"/" + rest.encode()
        building = building or main()
        scope.setdefault("state", {})
        scope["state"]["building"] = building
        with use(building):
            return await self.app(scope, receive, send)


async def _not_found(send) -> None:
    body = b'{"detail":"Building not found"}'
    await send(
        {
            "type": "http.response.start",
            "status": 404,
            "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())],
        }
    )
    await send({"type": "http.response.body", "body": body})
