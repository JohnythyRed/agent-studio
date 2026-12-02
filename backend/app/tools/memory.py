"""Long-term memory tools. Kept separate from the knowledge tools: an agent remembers things
across conversations only when it has these tools and the room has a memory base."""

from typing import Any

from ..db import SessionLocal
from ..keys import MissingCredential
from ..knowledge.service import recent_memories, room_kbs, save_memory, search
from ..models import KBChunk, Room
from ..plugins import register_tool
from ..providers.base import ProviderError
from .base import Tool, ToolContext, ToolError


def _memory_bases(db, ctx: ToolContext, name: str | None = None):
    kbs = room_kbs(db, ctx.room_id, ("memory",))
    if not kbs:
        raise ToolError("This room has no memory base, so nothing can be remembered.")
    if name:
        kbs = [kb for kb in kbs if kb.name.lower() == name.lower()]
        if not kbs:
            raise ToolError(f"No memory base named '{name}' in this room.")
    return kbs


def _sink(ctx: ToolContext):
    return ctx.record_usage or (lambda model, usage: 0.0)


def _format(c: KBChunk, kb_name: str) -> str:
    meta = c.meta or {}
    tags = f" tags: {', '.join(meta['tags'])}" if meta.get("tags") else ""
    who = f" by {meta['agent']}" if meta.get("agent") else ""
    date = c.created_at.strftime("%Y-%m-%d") if c.created_at else ""
    return f"[memory={c.id}] {kb_name} · {date}{who}{tags}\n{c.text}"


@register_tool
class MemorySave(Tool):
    name = "memory_save"
    description = (
        "Save a fact, decision, preference or lesson to long-term memory so it is available in future "
        "conversations. Write one self-contained note per call (who/what/why); do not save secrets."
    )
    label = {"cs": "Paměť: uložit", "en": "Memory: save"}
    parameters = {
        "type": "object",
        "properties": {
            "content": {"type": "string", "description": "The note, understandable without the conversation"},
            "tags": {"type": "array", "items": {"type": "string"}},
            "memory_base": {"type": "string", "description": "Optional, when the room has several"},
        },
        "required": ["content"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        content = (args.get("content") or "").strip()
        if not content:
            raise ToolError("Nothing to save.")
        tags = [str(t) for t in args.get("tags") or []][:10]
        with SessionLocal() as db:
            kb = _memory_bases(db, ctx, args.get("memory_base"))[0]
            try:
                chunk = await save_memory(
                    db,
                    kb,
                    content,
                    tags,
                    {"agent": ctx.agent_name, "run_id": ctx.run_id},
                    _sink(ctx),
                    db.get(Room, ctx.room_id),
                )
            except (ProviderError, MissingCredential) as exc:
                raise ToolError(str(exc)) from exc
            return f"Saved as memory={chunk.id} in '{kb.name}'."


@register_tool
class MemorySearch(Tool):
    name = "memory_search"
    description = (
        "Search long-term memory (notes saved in earlier conversations). Leave query empty to list the most "
        "recent memories. Check memory at the start of a task when past context could matter."
    )
    label = {"cs": "Paměť: hledat", "en": "Memory: search"}
    parameters = {
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "top_k": {"type": "integer", "minimum": 1, "maximum": 30, "description": "Default 8"},
        },
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        top_k = int(args.get("top_k") or 8)
        query = (args.get("query") or "").strip()
        with SessionLocal() as db:
            kbs = _memory_bases(db, ctx)
            names = {kb.id: kb.name for kb in kbs}
            if not query:
                chunks = recent_memories(db, list(names), top_k)
            else:
                try:
                    hits = await search(db, kbs, query, top_k, _sink(ctx), db.get(Room, ctx.room_id))
                except (ProviderError, MissingCredential) as exc:
                    raise ToolError(str(exc)) from exc
                ids = [h.chunk_id for h in hits]
                by_id = {c.id: c for c in db.query(KBChunk).filter(KBChunk.id.in_(ids))}
                chunks = [by_id[i] for i in ids if i in by_id]
            if not chunks:
                return "No memories found."
            return "\n\n".join(_format(c, names.get(c.kb_id, "")) for c in chunks)


@register_tool
class MemoryForget(Tool):
    name = "memory_forget"
    description = "Delete a memory that is wrong or outdated (use the memory id from memory_search)."
    label = {"cs": "Paměť: zapomenout", "en": "Memory: forget"}
    requires_approval_default = True
    parameters = {
        "type": "object",
        "properties": {"memory_id": {"type": "integer"}},
        "required": ["memory_id"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        with SessionLocal() as db:
            allowed = {kb.id for kb in _memory_bases(db, ctx)}
            chunk = db.get(KBChunk, int(args["memory_id"]))
            if chunk is None or chunk.kb_id not in allowed or chunk.document_id is not None:
                raise ToolError("No such memory in this room.")
            db.delete(chunk)
            db.commit()
            return f"Forgot memory={args['memory_id']}."
