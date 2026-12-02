"""Background indexing: extract → chunk → (contextual chunks) → embed → store."""

import asyncio
import logging
from pathlib import Path

from sqlalchemy import delete, select

from .. import buildings
from ..config import get_settings
from ..db import SessionLocal
from ..keys import MissingCredential, resolve_key
from ..models import KBChunk, KBDocument, KnowledgeBase
from ..plugins import PROVIDERS
from ..providers.base import ChatMessage, ChatRequest, ProviderError, StreamCallbacks
from ..settings_store import effective_limits
from .chunking import chunk_sections
from .extract import ExtractionError, extract, join_sections
from .service import (
    chunk_index_text,
    chunking_of,
    db_usage_sink,
    embed_texts,
    embedding_signature,
    index_signature,
)

log = logging.getLogger(__name__)

# The whole document is sent with every chunk (cached), so very long ones are truncated.
CONTEXT_DOC_CHARS = 150_000
CONTEXT_CONCURRENCY = 4

CONTEXT_PROMPT = (
    "Here is a chunk of the document above:\n<chunk>\n{chunk}\n</chunk>\n\n"
    "Write a short, succinct context (1–2 sentences) that situates this chunk within the whole "
    "document, to improve search retrieval of the chunk. Mention what the document is and which "
    "part/topic the chunk belongs to. Use the document's language. Answer only with the context."
)


def file_path(kb_id: str, doc_id: str, filename: str) -> Path:
    folder = get_settings().data_dir / "kb" / kb_id
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{doc_id}{Path(filename).suffix.lower()}"


class IndexingStopped(Exception):
    pass


class _LoopState:
    def __init__(self) -> None:
        # (building, document id): workers process documents of every building.
        self.queue: asyncio.Queue[tuple[buildings.Building, str]] = asyncio.Queue()
        self.queued: set[tuple[str, str]] = set()
        self.workers: list[asyncio.Task] = []


class IngestManager:
    """In-process job queue. State is kept per event loop (the app normally has exactly one)."""

    def __init__(self) -> None:
        self._states: dict[asyncio.AbstractEventLoop, _LoopState] = {}

    def _state(self) -> _LoopState:
        loop = asyncio.get_running_loop()
        if loop not in self._states:
            self._states[loop] = _LoopState()
        return self._states[loop]

    def start(self, workers: int = 2) -> None:
        state = self._state()
        if state.workers:
            return
        state.workers = [asyncio.create_task(self._worker(state)) for _ in range(workers)]
        for b in buildings.all_buildings(include_archived=False):
            with buildings.use(b), SessionLocal() as db:
                # Resume work interrupted by a restart.
                for doc in db.scalars(select(KBDocument).where(KBDocument.status.in_(("pending", "processing")))):
                    self.enqueue(doc.id)

    async def stop(self) -> None:
        state = self._states.pop(asyncio.get_running_loop(), None)
        if state is None:
            return
        for task in state.workers:
            task.cancel()
        await asyncio.gather(*state.workers, return_exceptions=True)

    def enqueue(self, doc_id: str) -> None:
        """Index a document of the current building."""
        state = self._state()
        building = buildings.current()
        key = (building.id, doc_id)
        if key not in state.queued:
            state.queued.add(key)
            state.queue.put_nowait((building, doc_id))

    async def _worker(self, state: _LoopState) -> None:
        while True:
            building, doc_id = await state.queue.get()
            try:
                with buildings.use(building):
                    await process_document(doc_id)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Indexing of %s crashed", doc_id)
            finally:
                state.queued.discard((building.id, doc_id))

    async def drain(self) -> None:
        """Wait until all queued documents are processed (used by tests)."""
        state = self._state()
        while state.queued:
            await asyncio.sleep(0.05)


ingest_manager = IngestManager()


def _check_monthly_limit(db) -> None:
    from ..engine.runner import month_usage

    limit = (effective_limits(db) or {}).get("monthly_cost_usd")
    if limit is not None and month_usage(db)[0] >= limit:
        raise IndexingStopped("Monthly cost limit reached – indexing paused. Raise the limit in Settings.")


async def _contextualize(db, kb: KnowledgeBase, document_text: str, chunks: list[str], sink, progress) -> list[str]:
    cfg = kb.contextual or {}
    provider = PROVIDERS.get(cfg.get("provider", ""))
    if provider is None:
        raise ProviderError(f"Unknown provider '{cfg.get('provider')}' for contextual chunks")
    api_key, base_url = resolve_key(
        db, provider.id, cfg.get("credential_id"), None, f"contextual chunks of '{kb.name}'"
    )
    system = f"<document>\n{document_text[:CONTEXT_DOC_CHARS]}\n</document>"
    params = {"cache_system": True, "max_tokens": 400, "effort": "low", "show_thinking": False}
    semaphore = asyncio.Semaphore(CONTEXT_CONCURRENCY)
    done = 0

    async def one(chunk: str) -> str:
        nonlocal done
        async with semaphore:
            resp = await provider.chat(
                ChatRequest(
                    model=cfg["model"],
                    system=system,
                    messages=[ChatMessage(role="user", text=CONTEXT_PROMPT.format(chunk=chunk))],
                    tools=[],
                    params=params,
                    api_key=api_key,
                    base_url=base_url,
                ),
                StreamCallbacks(),
            )
            sink(resp.model, resp.usage)
            done += 1
            await progress(0.15 + 0.5 * done / len(chunks))
            return resp.message.text.strip()

    # Warm the cache with the first chunk, then run the rest in parallel.
    first = [await one(chunks[0])] if chunks else []
    return first + list(await asyncio.gather(*(one(c) for c in chunks[1:])))


async def process_document(doc_id: str) -> None:
    with SessionLocal() as db:
        doc = db.get(KBDocument, doc_id)
        if doc is None:
            return
        kb = db.get(KnowledgeBase, doc.kb_id)
        if kb is None:
            return
        doc.status, doc.progress, doc.error = "processing", 0.02, None
        db.commit()

        async def progress(value: float) -> None:
            doc.progress = round(min(value, 0.99), 3)
            db.commit()

        try:
            _check_monthly_limit(db)
            sections = extract(file_path(kb.id, doc.id, doc.filename), doc.filename)
            doc.text, page_offsets = join_sections(sections)
            c = chunking_of(kb)
            drafts = chunk_sections(sections, c["size"], c["overlap"])
            if not drafts:
                raise ExtractionError("No text found in the document.")
            await progress(0.15)

            contexts = [""] * len(drafts)
            if kb.kind == "vector" and (kb.contextual or {}).get("enabled"):
                sink = db_usage_sink(db, "contextual", kb.id)
                contexts = await _contextualize(db, kb, doc.text, [d.text for d in drafts], sink, progress)
                _check_monthly_limit(db)
            await progress(0.65)

            embeddings: list[bytes | None] = [None] * len(drafts)
            signature = embedding_signature(kb) if kb.kind == "vector" else None
            if signature:
                embeddings = list(
                    await embed_texts(
                        db,
                        kb,
                        [chunk_index_text(d.text, ctx) for d, ctx in zip(drafts, contexts, strict=True)],
                        "document",
                        db_usage_sink(db, "embedding", kb.id),
                    )
                )
            await progress(0.95)

            db.execute(delete(KBChunk).where(KBChunk.document_id == doc.id))
            for i, (draft, ctx, vec) in enumerate(zip(drafts, contexts, embeddings, strict=True)):
                db.add(
                    KBChunk(
                        kb_id=kb.id,
                        document_id=doc.id,
                        position=i,
                        text=draft.text,
                        context=ctx,
                        meta=draft.meta,
                        embedding=vec,
                        embedding_model=signature if vec is not None else None,
                    )
                )
            doc.chunk_count = len(drafts)
            doc.meta = {
                **(doc.meta or {}),
                "pages": len(page_offsets) or None,
                "page_offsets": page_offsets,
                "chars": len(doc.text),
                "index_signature": index_signature(kb),
            }
            doc.status, doc.progress = "ready", 1.0
            db.commit()
        except (ExtractionError, ProviderError, MissingCredential, IndexingStopped, ValueError) as exc:
            db.rollback()
            doc = db.get(KBDocument, doc_id)
            if doc is not None:
                doc.status, doc.error = "error", str(exc)
                db.commit()
        except Exception as exc:
            db.rollback()
            log.exception("Indexing failed for %s", doc_id)
            doc = db.get(KBDocument, doc_id)
            if doc is not None:
                doc.status, doc.error = "error", f"Internal error: {type(exc).__name__}: {exc}"
                db.commit()


async def reembed_memories(kb_id: str) -> int:
    """Memories have no source file, so a reindex re-embeds them in place."""
    with SessionLocal() as db:
        kb = db.get(KnowledgeBase, kb_id)
        if kb is None:
            return 0
        chunks = db.scalars(select(KBChunk).where(KBChunk.kb_id == kb_id, KBChunk.document_id.is_(None))).all()
        signature = embedding_signature(kb)
        if not chunks:
            return 0
        if signature is None:
            for c in chunks:
                c.embedding, c.embedding_model = None, None
        else:
            packed = await embed_texts(
                db, kb, [c.text for c in chunks], "document", db_usage_sink(db, "embedding", kb_id)
            )
            for c, vec in zip(chunks, packed, strict=True):
                c.embedding, c.embedding_model = vec, signature
        db.commit()
        return len(chunks)
