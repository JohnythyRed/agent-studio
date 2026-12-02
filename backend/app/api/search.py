"""Search across the app: conversations, tasks, rooms and agents, room files, knowledge bases, MCP servers,
connections, model API keys (names only), users, roles and the activity log.

Only what the user may see comes back – the same rules as the pages of those sections: conversations as in
the room view (own ones, all in rooms they edit), room files for rooms they can use, the rest per area.
`since`/`until` limit results to a time window (messages, last changes, file times, log entries).
"""

import re
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, Depends, Query
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from .. import audit
from ..access import Principal
from ..config import get_settings
from ..db import fold, get_db
from ..knowledge.service import keyword_search
from ..models import (
    Agent,
    AuditEntry,
    Connector,
    Conversation,
    Credential,
    KBChunk,
    KBDocument,
    KnowledgeBase,
    McpServer,
    Message,
    Role,
    Room,
    Task,
    User,
)
from .auth import current, require_auth

router = APIRouter(prefix="/api", tags=["search"], dependencies=[Depends(require_auth)])

TYPES = (
    "conversations",
    "tasks",
    "rooms",
    "files",
    "knowledge",
    "mcp",
    "connectors",
    "keys",
    "users",
    "roles",
    "activity",
)
TEXT_SUFFIXES = {".md", ".txt", ".csv", ".json", ".html", ".htm", ".py", ".js", ".ts", ".xml", ".yaml", ".yml", ".log"}
MAX_FILE_BYTES = 1_000_000
MAX_FILES = 3000


def snippet(text: str, query: str, width: int = 160) -> str | None:
    """A piece of `text` around the first match (diacritics-insensitive), or None."""
    folded, q = fold(text), fold(query.strip())
    if not q:
        return None
    pos = folded.find(q)
    if pos < 0:
        words = [w for w in q.split() if len(w) > 2]
        hits = [folded.find(w) for w in words]
        if not words or any(h < 0 for h in hits):
            return None
        pos = min(hits)
    start = max(0, pos - width // 3)
    piece = re.sub(r"\s+", " ", text[start : start + width]).strip()
    return ("…" if start else "") + piece + ("…" if start + width < len(text) else "")


def _matches(column, query: str):
    """SQL filter: every word appears, case- and diacritics-insensitive (fold() is registered in db.py)."""
    words = [w for w in fold(query).split() if len(w) > 2] or [fold(query)]
    return and_(*(func.fold(column).like(f"%{w}%") for w in words))


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


class Window:
    """The optional time window, usable in SQL (`where`) and in Python (`ok`)."""

    def __init__(self, since: datetime | None, until: datetime | None) -> None:
        self.since, self.until = _aware(since), _aware(until)

    def where(self, stmt, column):
        if self.since:
            stmt = stmt.where(column >= self.since)
        if self.until:
            stmt = stmt.where(column <= self.until)
        return stmt

    def ok(self, value: datetime | None) -> bool:
        if not (self.since or self.until):
            return True
        value = _aware(value)
        if value is None:
            return False
        return (not self.since or value >= self.since) and (not self.until or value <= self.until)


@router.get("/search")
def search(
    q: str = Query(min_length=2, max_length=200),
    types: str = ",".join(TYPES),
    limit: int = Query(20, ge=1, le=100),
    since: datetime | None = None,
    until: datetime | None = None,
    p: Principal = Depends(current),
    db: Session = Depends(get_db),
):
    wanted = {t for t in types.split(",") if t in TYPES}
    win = Window(since, until)
    rooms = {r.id: r for r in db.scalars(select(Room)) if p.can("rooms", "view", r.id)}
    out: dict[str, list] = {t: [] for t in wanted}

    if "conversations" in wanted:
        stmt = (
            select(Message, Conversation)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(Conversation.room_id.in_(list(rooms) or [""]), Conversation.deleted_at.is_(None))
            .where(or_(_matches(Message.content, q), _matches(Conversation.title, q)))
            .order_by(Message.created_at.desc())
            .limit(2000)
        )
        stmt = win.where(stmt, Message.created_at)
        seen: set[str] = set()
        for msg, conv in db.execute(stmt):
            if conv.id in seen:
                continue
            visible = p.can("rooms", "edit", conv.room_id) or (
                conv.user_id == p.user_id and p.can("rooms", "use", conv.room_id)
            )
            if not visible:
                continue
            piece = snippet(msg.content, q) or snippet(conv.title, q)
            if piece is None:
                continue
            seen.add(conv.id)
            out["conversations"].append(
                {
                    "conversation_id": conv.id,
                    "title": conv.title,
                    "room_id": conv.room_id,
                    "room_name": rooms[conv.room_id].name,
                    "role": msg.role,
                    "snippet": piece,
                    "at": msg.created_at,
                }
            )
            if len(out["conversations"]) >= limit:
                break

    if "tasks" in wanted:
        stmt = (
            select(Task)
            .where(Task.room_id.in_(list(rooms) or [""]), Task.deleted_at.is_(None))
            .where(or_(_matches(Task.title, q), _matches(Task.description, q), _matches(Task.result, q)))
            .order_by(Task.updated_at.desc())
            .limit(500)
        )
        stmt = win.where(stmt, Task.updated_at)
        for task in db.scalars(stmt):
            piece = snippet(task.title, q) or snippet(task.description, q) or snippet(task.result, q)
            if piece is None:
                continue
            out["tasks"].append(
                {
                    "task_id": task.id,
                    "title": task.title,
                    "status": task.status,
                    "room_id": task.room_id,
                    "room_name": rooms[task.room_id].name,
                    "snippet": piece,
                }
            )
            if len(out["tasks"]) >= limit:
                break

    if "rooms" in wanted:
        for room in rooms.values():
            if not win.ok(room.updated_at):
                continue
            piece = snippet(room.name, q) or snippet(room.description or "", q)
            if piece:
                out["rooms"].append({"room_id": room.id, "name": room.name, "kind": "room", "snippet": piece})
        agents = db.scalars(select(Agent).where(Agent.room_id.in_(list(rooms) or [""])))
        for agent in agents:
            if not win.ok(agent.updated_at):
                continue
            piece = snippet(agent.name, q) or snippet(agent.description or "", q) or snippet(agent.system_prompt, q)
            if piece:
                out["rooms"].append(
                    {
                        "room_id": agent.room_id,
                        "agent_id": agent.id,
                        "name": agent.name,
                        "room_name": rooms[agent.room_id].name,
                        "kind": "agent",
                        "snippet": piece,
                    }
                )
        out["rooms"] = out["rooms"][:limit]

    if "files" in wanted:
        out["files"] = _files(rooms, p, q, limit, win)

    if "knowledge" in wanted:
        kbs = {k.id: k for k in db.scalars(select(KnowledgeBase)) if p.can("knowledge", "view", k.id)}
        ids = keyword_search(db, list(kbs), q, limit * 3)
        seen_docs: set[str] = set()
        for chunk_id in ids:
            chunk = db.get(KBChunk, chunk_id)
            if chunk is None or not win.ok(chunk.updated_at or chunk.created_at):
                continue
            key = chunk.document_id or f"memory-{chunk.id}"
            if key in seen_docs:
                continue
            seen_docs.add(key)
            doc = db.get(KBDocument, chunk.document_id) if chunk.document_id else None
            kb = kbs[chunk.kb_id]
            out["knowledge"].append(
                {
                    "kb_id": kb.id,
                    "kb_name": kb.name,
                    "document_id": doc.id if doc else None,
                    "title": doc.filename if doc else "",
                    "kind": "document" if doc else "memory",
                    "snippet": snippet(chunk.text, q) or chunk.text[:160],
                }
            )
            if len(out["knowledge"]) >= limit:
                break

    if "mcp" in wanted:
        for server in db.scalars(select(McpServer).order_by(McpServer.name)):
            if not p.can("mcp", "view", server.id) or not win.ok(server.updated_at):
                continue
            tools = " ".join(f"{t.get('name', '')} {t.get('description') or ''}" for t in server.tools_cache or [])
            piece = snippet(server.name, q) or snippet(server.description or "", q) or snippet(tools, q)
            if piece:
                out["mcp"].append({"id": server.id, "name": server.name, "snippet": piece})
        out["mcp"] = out["mcp"][:limit]

    if "connectors" in wanted:
        for c in db.scalars(select(Connector).order_by(Connector.name)):
            if not p.can("connectors", "view", c.id) or not win.ok(c.updated_at):
                continue
            piece = snippet(c.name, q) or snippet(c.description or "", q)
            if piece:
                out["connectors"].append({"id": c.id, "name": c.name, "kind": c.kind, "snippet": piece})
        out["connectors"] = out["connectors"][:limit]

    if "keys" in wanted:  # names and providers only – never the secret
        for cred in db.scalars(select(Credential).order_by(Credential.label)):
            visible = (
                p.can("credentials", "view", cred.id) if cred.room_id is None else p.can("rooms", "edit", cred.room_id)
            )
            if not visible or not win.ok(cred.created_at):
                continue
            piece = snippet(cred.label, q) or snippet(cred.provider, q)
            if piece:
                room = rooms.get(cred.room_id or "")
                out["keys"].append(
                    {
                        "id": cred.id,
                        "label": cred.label,
                        "provider": cred.provider,
                        "room_id": cred.room_id,
                        "room_name": room.name if room else "",
                        "snippet": piece,
                    }
                )
        out["keys"] = out["keys"][:limit]

    if "users" in wanted:
        ids = p.ids("users", "view")
        for user in db.scalars(select(User).order_by(User.username)):
            if (ids is not None and user.id not in ids and user.id != p.user_id) or not win.ok(user.created_at):
                continue
            piece = snippet(user.username, q) or snippet(user.display_name or "", q)
            if piece:
                out["users"].append(
                    {"id": user.id, "username": user.username, "display_name": user.display_name, "snippet": piece}
                )
        out["users"] = out["users"][:limit]

    if "roles" in wanted:
        all_roles = p.can("users", "view") or p.can("roles", "view")
        role_ids = p.ids("roles", "view") or set()
        for role in db.scalars(select(Role).order_by(Role.name)):
            if not (all_roles or role.id in role_ids) or not win.ok(role.created_at):
                continue
            piece = snippet(role.name, q) or snippet(role.description or "", q)
            if piece:
                out["roles"].append({"id": role.id, "name": role.name, "snippet": piece})
        out["roles"] = out["roles"][:limit]

    if "activity" in wanted:
        # Matched in Python so that the readable labels ("Vytvoření pokoje") are searched too.
        stmt = select(AuditEntry).order_by(AuditEntry.id.desc()).limit(3000)
        if not p.can("audit", "view"):
            stmt = stmt.where(AuditEntry.user_id == p.user_id)
        for entry in db.scalars(win.where(stmt, AuditEntry.at)):
            names = audit.label(entry.action)
            text = " · ".join(x for x in (names["cs"], entry.target_name, entry.username, entry.source_detail) if x)
            if snippet(f"{text} {names['en']} {entry.action}", q) is None:
                continue
            piece = snippet(text, q) or text[:160]
            out["activity"].append(
                {
                    "id": entry.id,
                    "at": entry.at,
                    "label": names,
                    "username": entry.username,
                    "target_name": entry.target_name,
                    "room_id": entry.room_id,
                    "snippet": piece,
                }
            )
            if len(out["activity"]) >= limit:
                break

    return {"query": q, "results": out, "total": sum(len(v) for v in out.values())}


def _files(rooms: dict[str, Room], p: Principal, q: str, limit: int, win: Window) -> list[dict]:
    """File names and the content of text files in the workspaces of rooms the user can use."""
    base = get_settings().workspaces_dir
    found, scanned = [], 0
    needle = fold(q)
    for room_id, room in rooms.items():
        if not p.can("rooms", "use", room_id):
            continue
        root = base / room_id
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*")):
            if scanned >= MAX_FILES or len(found) >= limit:
                return found
            if not path.is_file() or path.is_symlink():
                continue
            if not win.ok(datetime.fromtimestamp(path.stat().st_mtime, UTC)):
                continue
            scanned += 1
            rel = path.relative_to(root).as_posix()
            hit = needle in fold(rel)
            piece = rel if hit else None
            if not hit and path.suffix.lower() in TEXT_SUFFIXES and path.stat().st_size <= MAX_FILE_BYTES:
                piece = snippet(_read(path), q)
            if piece:
                found.append({"room_id": room_id, "room_name": room.name, "path": rel, "snippet": piece})
    return found


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
