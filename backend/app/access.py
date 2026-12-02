"""Who may do what: roles are lists of rules, a request acts as one user (session or API token).

A rule = what it concerns (area), which items (all of them or selected ones) and how far (level):
    {"area": "rooms", "scope": "selected", "ids": ["<room id>"], "level": "use"}

Levels are ordered view < use < edit; "use" exists only for rooms (run them, own conversations).
Several rules for one area add up: the highest level that covers an item wins. Creating new items
of an area needs a rule with scope "all" (selected rules only reach existing items).
"""

import re
from dataclasses import dataclass, field
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import object_session

LEVELS = {"view": 1, "use": 2, "edit": 3}

# area -> (levels it supports, whether rules can pick individual items)
AREAS: dict[str, tuple[tuple[str, ...], bool]] = {
    "rooms": (("view", "use", "edit"), True),
    "knowledge": (("view", "edit"), True),
    "mcp": (("view", "edit"), True),
    # External APIs and databases agents may use (connectors).
    "connectors": (("view", "edit"), True),
    # Model API keys (global ones; a room's own keys are managed by editors of that room).
    "credentials": (("view", "edit"), True),
    "templates": (("view", "edit"), False),
    # The whole app's spending; everybody always sees their own.
    "usage": (("view",), False),
    "settings": (("view", "edit"), False),
    "users": (("view", "edit"), True),
    "roles": (("view", "edit"), True),
    # The activity log of everyone (everybody always sees their own actions).
    "audit": (("view",), False),
    # The prompt library (categories and prompts); assigning prompts to agents needs the room edit right.
    "prompts": (("view", "edit"), False),
    # Skills (SKILL.md instructions agents load on demand); giving one to an agent needs the room edit right.
    "skills": (("view", "edit"), False),
    # Tools made without code (HTTP templates, Python in the sandbox); items = tools.
    "custom_tools": (("view", "edit"), True),
    # Creating and revoking API keys on behalf of other users (items = users). Only for users whose
    # permissions you have yourself (Principal.covers), so a key never gives you more than you have.
    "user_tokens": (("edit",), True),
}

AREA_LABELS = {
    "rooms": {"cs": "Pokoje a agenti", "en": "Rooms and agents"},
    "knowledge": {"cs": "Znalostní báze", "en": "Knowledge bases"},
    "mcp": {"cs": "MCP servery", "en": "MCP servers"},
    "connectors": {"cs": "Připojení (API a databáze)", "en": "Connections (APIs and databases)"},
    "credentials": {"cs": "API klíče modelů", "en": "Model API keys"},
    "templates": {"cs": "Šablony pokojů", "en": "Room templates"},
    "usage": {"cs": "Útrata celé aplikace", "en": "Spending of the whole app"},
    "settings": {"cs": "Nastavení aplikace", "en": "App settings"},
    "users": {"cs": "Uživatelé", "en": "Users"},
    "roles": {"cs": "Role a oprávnění", "en": "Roles and permissions"},
    "audit": {"cs": "Záznam aktivity všech", "en": "Everyone's activity log"},
    "prompts": {"cs": "Knihovna promptů", "en": "Prompt library"},
    "skills": {"cs": "Skilly agentů", "en": "Agent skills"},
    "custom_tools": {"cs": "Vlastní nástroje", "en": "Custom tools"},
    "user_tokens": {"cs": "API klíče za jiné uživatele", "en": "API keys for other users"},
}


def normalize_rules(rules: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Validated, canonical rules; raises ValueError on nonsense."""
    out = []
    for r in rules:
        area = r.get("area")
        if area not in AREAS:
            raise ValueError(f"Unknown area '{area}'")
        levels, itemized = AREAS[area]
        level = r.get("level")
        if level not in levels:
            raise ValueError(f"Area '{area}' has no level '{level}' (choose {', '.join(levels)})")
        scope = r.get("scope", "all")
        if scope not in ("all", "selected") or (scope == "selected" and not itemized):
            raise ValueError(f"Area '{area}' supports only scope 'all'")
        ids = sorted({str(i) for i in r.get("ids") or []}) if scope == "selected" else []
        if scope == "selected" and not ids:
            continue  # selected nothing = no rule
        out.append({"area": area, "scope": scope, "ids": ids, "level": level})
    return out


@dataclass
class Principal:
    """The user a request acts as, with their resolved permissions."""

    user_id: str
    username: str
    is_admin: bool
    rules: list[dict[str, Any]] = field(default_factory=list)
    via_token: bool = False
    token_name: str = ""
    # The alpha administrator (manages buildings, may enter all of them).
    is_alpha: bool = False
    # Whether the current building is trusted with server-level things (see buildings.Building.trusted).
    trusted_building: bool = False
    # Rooms in the trash: invisible to everyone (also admins) until restored (trash.py).
    hidden_rooms: frozenset[str] = frozenset()
    # An end user of the simple chat (Role.chat_only): only the API routes in CHAT_ROUTES.
    chat_only: bool = False

    def server_level(self, area: str = "settings", level: str = "edit") -> bool:
        """Things that run on this machine or reach its network (stdio MCP, local network, code outside the
        sandbox): the alpha administrator, or holders of the right in a trusted building."""
        return self.is_alpha or (self.trusted_building and self.can(area, level))

    def level(self, area: str, item_id: str | None = None) -> int:
        """Highest level for one item (or, with item_id None, for the whole area = scope all)."""
        if area == "rooms" and item_id is not None and item_id in self.hidden_rooms:
            return 0
        if self.is_admin:
            return LEVELS["edit"]
        best = 0
        for r in self.rules:
            if r["area"] != area:
                continue
            if r["scope"] == "all" or (item_id is not None and item_id in r["ids"]):
                best = max(best, LEVELS[r["level"]])
        return best

    def can(self, area: str, level: str, item_id: str | None = None) -> bool:
        return self.level(area, item_id) >= LEVELS[level]

    def ids(self, area: str, level: str = "view") -> set[str] | None:
        """Items reachable at `level`: None means all of them (rooms: minus `hidden_rooms`, filter those too)."""
        if self.can(area, level):
            return None
        need = LEVELS[level]
        return {i for r in self.rules if r["area"] == area and LEVELS[r["level"]] >= need for i in r["ids"]}

    def visible(self, area: str, item_id: str, level: str = "view") -> bool:
        return self.can(area, level, item_id)

    # --- raising helpers for the API ---------------------------------------------------

    def require(self, area: str, level: str, item_id: str | None = None) -> None:
        """404 when the item is not even visible (do not reveal it exists), 403 when the level is too low."""
        if self.can(area, level, item_id):
            return
        if item_id is not None and not self.can(area, "view", item_id):
            raise HTTPException(404, "Not found")
        raise HTTPException(403, "forbidden")

    def covers(self, rules: list[dict[str, Any]], is_admin: bool = False) -> bool:
        """Whether this principal already has every permission in `rules` (no granting what you lack)."""
        if self.is_admin:
            return True
        if is_admin:
            return False
        for r in rules:
            if r["scope"] == "all":
                if not self.can(r["area"], r["level"]):
                    return False
            elif not all(self.can(r["area"], r["level"], i) for i in r["ids"]):
                return False
        return True


def principal_for(user) -> Principal:
    role = user.role
    chat_only = bool(role and role.chat_only and not role.is_admin)
    rules = normalize_rules(role.rules or []) if role else []
    if chat_only:
        rules = chat_rules(rules)
    return Principal(
        user_id=user.id,
        username=user.username,
        is_admin=bool(role and role.is_admin),
        rules=rules,
        hidden_rooms=trashed_rooms(object_session(user)),
        chat_only=chat_only,
    )


# --- end users of the simple chat (/chat) -------------------------------------------------


def chat_rules(rules: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A chat-only role may use rooms and nothing more: other areas are dropped, "edit" becomes "use"."""
    return [{**r, "level": "use" if r["level"] == "edit" else r["level"]} for r in rules if r["area"] == "rooms"]


# (methods, route template) a chat-only user may call; everything else answers 403 "chat_only".
# Room and conversation checks still apply on top (own conversations of rooms with "use").
_CHAT_ROUTES: list[tuple[str, str]] = [
    ("GET PATCH POST", "/api/auth/.*"),
    ("GET PUT", "/api/me/ui"),
    ("POST", "/api/me/ui/recent"),
    ("GET PUT POST", "/api/me/notifications(/test)?"),
    ("GET POST DELETE", "/api/notifications(/.*)?"),
    ("GET", "/api/meta"),
    ("GET", "/api/rooms"),
    ("GET", "/api/rooms/{room_id}"),
    ("GET POST", "/api/rooms/{room_id}/conversations"),
    ("POST", "/api/rooms/{room_id}/uploads"),
    ("GET", "/api/rooms/{room_id}/(files|preview)/{path:path}"),
    ("GET PATCH DELETE", "/api/conversations/{conv_id}"),
    ("POST", "/api/conversations/{conv_id}/messages"),
    ("GET", "/api/runs/{run_id}(/usage|/stream)?"),
    ("POST", "/api/runs/{run_id}/(cancel|approvals_enabled)"),
    ("POST", "/api/runs/{run_id}/approvals/{approval_id}"),
    ("POST", "/api/runs/{run_id}/questions/{question_id}"),
    ("GET", "/api/(pending|events/stream)"),
]
CHAT_ROUTES = [
    (set(methods.split()), re.compile(pattern.replace("{", r"\{").replace("}", r"\}") + "$"))
    for methods, pattern in _CHAT_ROUTES
]


def chat_allowed(method: str, route: str) -> bool:
    """Whether a chat-only user may call this route (its template, e.g. /api/runs/{run_id})."""
    return any(method in methods and pattern.match(route) for methods, pattern in CHAT_ROUTES)


def trashed_rooms(db) -> frozenset[str]:
    if db is None:
        from .db import SessionLocal

        with SessionLocal() as own:
            return trashed_rooms(own)
    from .models import Room

    return frozenset(db.scalars(select(Room.id).where(Room.deleted_at.is_not(None))))


def system_principal() -> Principal:
    """For background work started by the app itself (tests, migrations)."""
    return Principal(user_id="", username="system", is_admin=True)
