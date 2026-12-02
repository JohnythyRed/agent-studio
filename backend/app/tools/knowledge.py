"""Tools that let agents use the knowledge bases (documents and RAG spaces) assigned to their room."""

from typing import Any

from ..db import SessionLocal
from ..keys import MissingCredential
from ..knowledge.service import Hit, room_kbs, search
from ..models import KBDocument, Room
from ..plugins import register_tool
from ..providers.base import ProviderError
from .base import Tool, ToolContext, ToolError

KB_KINDS = ("documents", "vector")


def _sink(ctx: ToolContext):
    return ctx.record_usage or (lambda model, usage: 0.0)


def _role_allowed(db, ctx: ToolContext, kbs: list) -> list:
    """Access by role, checked when searching (not when answering): room.config.kb_roles = {"<KB name>":
    ["<role name>", …]}. A KB not listed is open to everyone who may use the room; administrators see all;
    runs without a user (schedules) see only the open ones."""
    room = db.get(Room, ctx.room_id) if ctx.room_id else None
    rules = (room.config or {}).get("kb_roles") if room else None
    if not isinstance(rules, dict) or not rules:
        return kbs
    from ..models import Role, User

    user = db.get(User, ctx.user_id) if ctx.user_id else None
    role = db.get(Role, user.role_id) if user and user.role_id else None
    if role is not None and role.is_admin:
        return kbs
    out = []
    for kb in kbs:
        allowed = rules.get(kb.name)
        names = {str(r).lower() for r in allowed or []}
        if allowed is None or (role is not None and (role.name.lower() in names or role.id in names)):
            out.append(kb)
    return out


def _select(db, ctx: ToolContext, name: str | None):
    kbs = _role_allowed(db, ctx, room_kbs(db, ctx.room_id, KB_KINDS))
    if not kbs:
        raise ToolError("No knowledge base is assigned to this room (or your role may not use any).")
    if name:
        kbs = [kb for kb in kbs if kb.name.lower() == name.lower()]
        if not kbs:
            raise ToolError(f"No knowledge base named '{name}' in this room. Use kb_list.")
    return kbs


def format_hit(i: int, hit: Hit) -> str:
    where = [hit.filename or "note"]
    if hit.meta.get("page"):
        where.append(f"p. {hit.meta['page']}")
    if hit.meta.get("heading"):
        where.append(f"§ {hit.meta['heading']}")
    ref = f"doc={hit.document_id}" if hit.document_id else f"memory={hit.chunk_id}"
    return f"[{i}] {hit.kb_name} · {' · '.join(where)} ({ref}, chunk={hit.chunk_id})\n{hit.text}"


@register_tool
class KbList(Tool):
    name = "kb_list"
    description = "List the knowledge bases available to you and the documents in them (ids, pages, size)."
    label = {"cs": "Znalosti: přehled", "en": "Knowledge: list"}
    parameters = {"type": "object", "properties": {}}

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        with SessionLocal() as db:
            out = []
            for kb in _select(db, ctx, None):
                kind = "RAG (semantic + keyword search)" if kb.kind == "vector" else "documents (keyword search)"
                out.append(f"## {kb.name} – {kind}\n{kb.description}".rstrip())
                docs = db.query(KBDocument).filter(KBDocument.kb_id == kb.id).order_by(KBDocument.filename).all()
                for d in docs:
                    pages = f", {d.meta.get('pages')} pages" if (d.meta or {}).get("pages") else ""
                    state = "" if d.status == "ready" else f" [{d.status}]"
                    out.append(f"- {d.filename} (id={d.id}{pages}, {len(d.text)} chars){state}")
                if not docs:
                    out.append("- (no documents)")
            return "\n".join(out)


@register_tool
class KbSearch(Tool):
    name = "kb_search"
    description = (
        "Search the knowledge bases for passages relevant to a query. Returns numbered passages with their "
        "source (document, page, section). Cite sources in your answer. Use kb_read for more context."
    )
    label = {"cs": "Znalosti: hledání", "en": "Knowledge: search"}
    parameters = {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "What you are looking for, in natural language"},
            "top_k": {"type": "integer", "minimum": 1, "maximum": 20, "description": "Default 6"},
            "knowledge_base": {"type": "string", "description": "Optional: search only this knowledge base"},
        },
        "required": ["query"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        with SessionLocal() as db:
            kbs = _select(db, ctx, args.get("knowledge_base"))
            try:
                hits = await search(
                    db, kbs, args["query"], int(args.get("top_k") or 6), _sink(ctx), db.get(Room, ctx.room_id)
                )
            except (ProviderError, MissingCredential) as exc:
                raise ToolError(str(exc)) from exc
        if not hits:
            return "No matching passages found. Try other words or check kb_list."
        return "\n\n".join(format_hit(i, h) for i, h in enumerate(hits, 1))


@register_tool
class KbRead(Tool):
    name = "kb_read"
    description = (
        "Read the text of a document from the knowledge base, by page (PDF) or by character offset. "
        "Long documents are returned in parts; the result tells you the next offset."
    )
    label = {"cs": "Znalosti: čtení", "en": "Knowledge: read"}
    parameters = {
        "type": "object",
        "properties": {
            "document_id": {"type": "string", "description": "The doc id from kb_search / kb_list (or the file name)"},
            "page": {"type": "integer", "minimum": 1, "description": "Start at this page (paged documents)"},
            "offset": {"type": "integer", "minimum": 0, "description": "Start at this character"},
            "max_chars": {"type": "integer", "minimum": 500, "maximum": 30000, "description": "Default 8000"},
        },
        "required": ["document_id"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        with SessionLocal() as db:
            allowed = {kb.id for kb in _select(db, ctx, None)}
            doc = db.get(KBDocument, args["document_id"])
            if doc is None and allowed:
                # Agents often cite the file name instead of the id: accept it when it is unique in the room.
                same = (
                    db.query(KBDocument)
                    .filter(KBDocument.kb_id.in_(allowed), KBDocument.filename == str(args["document_id"]))
                    .all()
                )
                doc = same[0] if len(same) == 1 else None
            if doc is None or doc.kb_id not in allowed:
                raise ToolError("Document not found in this room's knowledge bases. Use kb_list.")
            offsets = (doc.meta or {}).get("page_offsets") or []
            start = int(args.get("offset") or 0)
            if args.get("page"):
                if not offsets:
                    raise ToolError("This document has no pages; use offset instead.")
                page = min(int(args["page"]), len(offsets))
                start = offsets[page - 1]
            limit = int(args.get("max_chars") or 8000)
            text = doc.text[start : start + limit]
            end = start + len(text)
            header = f"{doc.filename}: characters {start}–{end} of {len(doc.text)}"
            if offsets:
                first_page = max(i for i, o in enumerate(offsets, 1) if o <= start) if start >= offsets[0] else 1
                header += f" (from page {first_page} of {len(offsets)})"
            more = f"\n\n[… continue with offset={end}]" if end < len(doc.text) else "\n\n[end of document]"
            return f"{header}\n\n{text}{more}"
