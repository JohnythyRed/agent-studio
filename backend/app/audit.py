"""Activity log: who did what, from where (UI, API key, chat channel, schedule, webhook, agent).

Every changing API request (POST/PUT/PATCH/DELETE) is recorded by `AuditMiddleware` after it ran:
the route, its status, the acting user and the source. Request bodies are never stored – they can
hold passwords and API keys. Endpoints may add a readable target with `note(request, ...)`.
Things that happen outside requests (scheduled runs, agents' risky tool calls) use `record()`.
"""

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete

from .db import SessionLocal
from .models import Agent, AuditEntry, Conversation, EvalSet, Room, Run, Schedule, Webhook

log = logging.getLogger(__name__)

MUTATING = {"POST", "PUT", "PATCH", "DELETE"}
# Routes not worth a row (they fire constantly or only read).
SKIP = {
    "POST /api/kb/{kb_id}/search",
    "POST /api/auth/logout",
    "POST /api/runs/{run_id}/approvals_enabled",
    # Chat platforms call this for every message; channels/service.py records what matters.
    "POST /api/channels/{channel_id}/events",
    # Personal UI state: opening a room or a conversation, reading notifications.
    "POST /api/me/ui/recent",
    "PUT /api/me/ui",
    "POST /api/notifications/read",
}
# Path parameter -> model whose room an entry belongs to (for filtering by room and permissions).
ROOM_OF = {
    "agent_id": Agent,
    "conv_id": Conversation,
    "run_id": Run,
    "schedule_id": Schedule,
    "set_id": EvalSet,
    "hook_id": Webhook,
}
TARGET_PARAMS = (
    "room_id",
    "agent_id",
    "conv_id",
    "run_id",
    "schedule_id",
    "set_id",
    "hook_id",
    "kb_id",
    "server_id",
    "cred_id",
    "user_id",
    "role_id",
    "token_id",
    "task_id",
    "name",
)

L = lambda cs, en: {"cs": cs, "en": en}  # noqa: E731
LABELS: dict[str, dict[str, str]] = {
    "POST /api/auth/login": L("Přihlášení", "Login"),
    "POST /api/auth/login:failed": L("Neúspěšné přihlášení", "Failed login"),
    "POST /api/auth/password": L("Změna hesla", "Password change"),
    "POST /api/auth/setup": L("První nastavení", "Initial setup"),
    "POST /api/rooms": L("Vytvoření pokoje", "Room created"),
    "PUT /api/rooms/{room_id}": L("Úprava pokoje", "Room edited"),
    "DELETE /api/rooms/{room_id}": L("Smazání pokoje", "Room deleted"),
    "POST /api/rooms/import": L("Import pokoje", "Room imported"),
    "POST /api/rooms/{room_id}/agents": L("Přidání agenta", "Agent added"),
    "PUT /api/agents/{agent_id}": L("Úprava agenta", "Agent edited"),
    "DELETE /api/agents/{agent_id}": L("Smazání agenta", "Agent deleted"),
    "POST /api/agents/{agent_id}/versions/{number}/restore": L("Obnova verze agenta", "Agent version restored"),
    "POST /api/rooms/{room_id}/conversations": L("Nová konverzace", "New conversation"),
    "DELETE /api/conversations/{conv_id}": L("Smazání konverzace", "Conversation deleted"),
    "POST /api/conversations/{conv_id}/messages": L("Zadání úkolu (běh)", "Message sent (run)"),
    "POST /api/runs/{run_id}/cancel": L("Zastavení běhu", "Run stopped"),
    "POST /api/runs/{run_id}/approvals/{approval_id}": L("Rozhodnutí o schválení", "Approval decision"),
    "POST /api/runs/{run_id}/questions/{question_id}": L("Odpověď agentovi", "Answer to an agent"),
    "POST /api/runs/{run_id}/rerun": L("Opakování běhu", "Run repeated"),
    "POST /api/credentials": L("Přidání API klíče modelu", "Model API key added"),
    "PATCH /api/credentials/{cred_id}": L("Úprava API klíče modelu", "Model API key edited"),
    "DELETE /api/credentials/{cred_id}": L("Smazání API klíče modelu", "Model API key deleted"),
    "POST /api/users": L("Vytvoření uživatele", "User created"),
    "PUT /api/users/{user_id}": L("Úprava uživatele", "User edited"),
    "DELETE /api/users/{user_id}": L("Smazání uživatele", "User deleted"),
    "POST /api/roles": L("Vytvoření role", "Role created"),
    "PUT /api/roles/{role_id}": L("Úprava role", "Role edited"),
    "DELETE /api/roles/{role_id}": L("Smazání role", "Role deleted"),
    "POST /api/me/tokens": L("Nový API klíč", "API key created"),
    "DELETE /api/me/tokens/{token_id}": L("Zrušení API klíče", "API key revoked"),
    "PUT /api/settings": L("Změna nastavení", "Settings changed"),
    "POST /api/kb": L("Vytvoření znalostní báze", "Knowledge base created"),
    "PUT /api/kb/{kb_id}": L("Úprava znalostní báze", "Knowledge base edited"),
    "DELETE /api/kb/{kb_id}": L("Smazání znalostní báze", "Knowledge base deleted"),
    "POST /api/kb/{kb_id}/documents": L("Nahrání dokumentů", "Documents uploaded"),
    "DELETE /api/kb/{kb_id}/documents/{doc_id}": L("Smazání dokumentu", "Document deleted"),
    "POST /api/mcp": L("Přidání MCP serveru", "MCP server added"),
    "PUT /api/mcp/{server_id}": L("Úprava MCP serveru", "MCP server edited"),
    "DELETE /api/mcp/{server_id}": L("Smazání MCP serveru", "MCP server deleted"),
    "POST /api/rooms/{room_id}/schedules": L("Vytvoření plánu", "Schedule created"),
    "PUT /api/schedules/{schedule_id}": L("Úprava plánu", "Schedule edited"),
    "DELETE /api/schedules/{schedule_id}": L("Smazání plánu", "Schedule deleted"),
    "POST /api/schedules/{schedule_id}/run": L("Ruční spuštění plánu", "Schedule run by hand"),
    "POST /api/hooks/{schedule_id}/{token}": L("Příchozí webhook", "Incoming webhook"),
    "POST /api/rooms/{room_id}/webhooks": L("Přidání webhooku", "Webhook added"),
    "DELETE /api/webhooks/{hook_id}": L("Smazání webhooku", "Webhook deleted"),
    "POST /api/backups": L("Vytvoření zálohy", "Backup created"),
    "POST /api/backups/{name}/restore": L("Obnova ze zálohy", "Backup restored"),
    "DELETE /api/backups/{name}": L("Smazání zálohy", "Backup deleted"),
    "POST /api/evals/{set_id}/runs": L("Spuštění testovací sady", "Eval run started"),
    "schedule:run": L("Spuštění plánem", "Started by a schedule"),
    "webhook:run": L("Spuštění webhookem", "Started by a webhook"),
    "agent:tool": L("Akce agenta", "Agent action"),
    "channel:run": L("Zpráva z chatu (běh)", "Chat message (run)"),
    "channel:task": L("Úkol z chatu", "Task from chat"),
    "channel:link": L("Propojení chatovacího účtu", "Chat account linked"),
    "channel:blocked": L("Zpráva z chatu zablokována", "Chat message blocked"),
    "channel:flagged": L("Podezřelá zpráva z chatu", "Suspicious chat message"),
    "channel:approval": L("Schválení z chatu", "Approval from chat"),
    "channel:answer": L("Odpověď agentovi z chatu", "Answer from chat"),
    "POST /api/rooms/{room_id}/channels": L("Přidání chatovacího kanálu", "Chat channel added"),
    "PUT /api/channels/{channel_id}": L("Úprava chatovacího kanálu", "Chat channel edited"),
    "DELETE /api/channels/{channel_id}": L("Smazání chatovacího kanálu", "Chat channel deleted"),
    "POST /api/me/chat-link-code": L("Kód pro propojení chatu", "Chat link code"),
    "alpha:enter": L("Vstup alfa administrátora", "Alpha administrator entered"),
    "POST /api/floors": L("Vytvoření patra", "Floor created"),
    "PUT /api/floors/{floor_id}": L("Úprava patra", "Floor edited"),
    "PUT /api/floors/order": L("Změna pořadí pater", "Floors reordered"),
    "DELETE /api/floors/{floor_id}": L("Smazání patra", "Floor deleted"),
    "PUT /api/rooms/{room_id}/floor": L("Přesun pokoje do patra", "Room moved to a floor"),
    "PUT /api/rooms/{room_id}/agents/order": L("Změna pořadí agentů", "Agents reordered"),
    "POST /api/me/tokens/{token_id}/expire": L("Předčasné ukončení API klíče", "API key expired early"),
    "POST /api/users/{user_id}/tokens/{token_id}/expire": L(
        "Předčasné ukončení API klíče uživatele", "User's API key expired early"
    ),
    "POST /api/users/{user_id}/tokens": L("API klíč za jiného uživatele", "API key for another user"),
}


def label(action: str) -> dict[str, str]:
    if action in LABELS:
        return LABELS[action]
    if action.startswith("agent:tool:"):
        name = action.split(":", 2)[2]
        return {"cs": f"Agent: {name}", "en": f"Agent: {name}"}
    return {"cs": action, "en": action}


def record(
    action: str,
    *,
    source: str,
    user_id: str | None = None,
    username: str = "",
    source_detail: str = "",
    status: int | None = None,
    target_type: str = "",
    target_id: str = "",
    target_name: str = "",
    room_id: str | None = None,
    ip: str = "",
    details: dict[str, Any] | None = None,
) -> None:
    try:
        with SessionLocal() as db:
            db.add(
                AuditEntry(
                    action=action[:200],
                    source=source,
                    user_id=user_id,
                    username=username[:200],
                    source_detail=source_detail[:300],
                    status=status,
                    target_type=target_type[:40],
                    target_id=str(target_id)[:200],
                    target_name=target_name[:300],
                    room_id=room_id,
                    ip=ip[:64],
                    details=details or {},
                )
            )
            db.commit()
    except Exception:  # the log must never break the action itself
        log.exception("Could not write the audit log")


def note(request, **fields: Any) -> None:
    """Adds details to the entry the middleware writes for this request (e.g. the target's name)."""
    current = getattr(request.state, "audit", None) or {}
    request.state.audit = {**current, **fields}


def _room_and_target(params: dict[str, Any]) -> tuple[str | None, str, str, str]:
    """(room id, target type, target id, target name) from the route's path parameters."""
    target_key = next((k for k in TARGET_PARAMS if k in params), None)
    room_id = params.get("room_id")
    name = ""
    with SessionLocal() as db:
        if room_id is None:
            for key, model in ROOM_OF.items():
                if key in params:
                    row = db.get(model, params[key])
                    room_id = getattr(row, "room_id", None) if row else None
                    break
        if room_id:
            room = db.get(Room, room_id)
            name = room.name if room and target_key == "room_id" else ""
        if target_key == "agent_id" and (agent := db.get(Agent, params["agent_id"])):
            name = agent.name
    target_type = (target_key or "").removesuffix("_id")
    return room_id, target_type, str(params.get(target_key, "")) if target_key else "", name


def _created(body: bytes) -> dict[str, str] | None:
    """Id and name of the object a POST created (only these two are kept)."""
    try:
        data = json.loads(body)
    except ValueError:
        return None
    if isinstance(data, dict) and "id" not in data:
        data = next((v for v in data.values() if isinstance(v, dict) and "id" in v), data)
    if not isinstance(data, dict) or "id" not in data:
        return None
    name = next((str(data[k]) for k in ("name", "title", "username", "label") if data.get(k)), "")
    return {"id": str(data["id"]), "name": name[:300], "room_id": str(data.get("room_id") or "")}


class AuditMiddleware:
    """Pure ASGI (keeps SSE streaming intact): records changing API requests after they finish."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in MUTATING or not scope["path"].startswith("/api/"):
            return await self.app(scope, receive, send)
        status: dict[str, int] = {}
        body: list[bytes] = []

        async def capture(message):
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
            elif message["type"] == "http.response.body" and scope["method"] == "POST":
                # Kept only to read the new object's id and name below.
                if sum(len(b) for b in body) < 65536:
                    body.append(message.get("body", b""))
            await send(message)

        try:
            await self.app(scope, receive, capture)
        finally:
            try:
                await asyncio.to_thread(self._write, scope, status.get("code", 500), b"".join(body))
            except Exception:
                log.exception("Audit middleware failed")

    def _write(self, scope, code: int, body: bytes = b"") -> None:
        route = scope.get("route")
        template = getattr(route, "path", None) or scope["path"]
        action = f"{scope['method']} {template}"
        if action in SKIP:
            return
        state = scope.get("state") or {}
        principal = state.get("principal")
        extra: dict[str, Any] = dict(state.get("audit") or {})
        if action == "POST /api/auth/login" and code >= 400:
            action = "POST /api/auth/login:failed"
        elif principal is None and code in (401, 403, 404) and "username" not in extra:
            return  # anonymous noise (no session): nothing to attribute
        params = dict(scope.get("path_params") or {})
        params.pop("token", None)  # webhook tokens are secrets
        room_id, target_type, target_id, target_name = _room_and_target(params)
        if code == 201 and body:
            created = _created(body)
            if created:
                kind = template.rstrip("/").rsplit("/", 1)[-1]
                target_type = {"rooms": "room", "import": "room"}.get(kind, kind.removesuffix("s"))
                target_id, target_name = created["id"], created["name"] or target_name
                if target_type == "room":
                    room_id = created["id"]
                elif created.get("room_id"):
                    room_id = created["room_id"]
        client = scope.get("client") or ("", 0)
        source = extra.pop("source", None) or (
            "api"
            if principal is not None and principal.via_token
            else "webhook"
            if template.startswith("/api/hooks/")
            else "ui"
        )
        record(
            action,
            source=source,
            user_id=principal.user_id if principal else extra.pop("user_id", None),
            username=principal.username if principal else str(extra.pop("username", "")),
            source_detail=str(extra.pop("source_detail", "") or (principal.token_name if principal else "") or ""),
            status=code,
            target_type=str(extra.pop("target_type", target_type)),
            target_id=str(extra.pop("target_id", target_id)),
            target_name=str(extra.pop("target_name", target_name)),
            room_id=extra.pop("room_id", room_id),
            ip=str(client[0] or ""),
            details={k: v for k, v in extra.items() if isinstance(v, (str, int, float, bool, type(None)))},
        )


def prune(days: int) -> int:
    with SessionLocal() as db:
        cutoff = datetime.now(UTC) - timedelta(days=max(days, 1))
        result = db.execute(delete(AuditEntry).where(AuditEntry.at < cutoff))
        db.commit()
        return result.rowcount or 0
