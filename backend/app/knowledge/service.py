"""Knowledge base operations shared by the API, the indexing jobs and the agent tools."""

import re
from collections.abc import Callable
from dataclasses import dataclass, field

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..keys import resolve_key
from ..models import KBChunk, KBDocument, KnowledgeBase, Room, UsageRecord
from ..plugins import EMBEDDERS
from ..pricing import cost_of
from ..providers.base import ProviderError, Usage
from ..settings_store import get_setting
from . import vectors

DEFAULT_CHUNKING = {"size": 1500, "overlap": 200}
RRF_K = 60  # reciprocal rank fusion constant

# Callback that accounts for spending: (model, usage) -> cost in USD.
UsageSink = Callable[[str, Usage], float]


def chunking_of(kb: KnowledgeBase) -> dict:
    return {**DEFAULT_CHUNKING, **(kb.chunking or {})}


def embedding_signature(kb: KnowledgeBase) -> str | None:
    """Identifies the vector space; chunks embedded with another model are ignored until reindexed."""
    emb = kb.embedding or {}
    if not emb.get("provider") or not emb.get("model"):
        return None
    return f"{emb['provider']}:{emb['model']}"


def index_signature(kb: KnowledgeBase) -> str:
    """Everything that shapes the stored chunks; documents indexed with another one are stale."""
    ctx = kb.contextual or {}
    contextual = f"{ctx.get('provider')}:{ctx.get('model')}" if kb.kind == "vector" and ctx.get("enabled") else "-"
    c = chunking_of(kb)
    return f"{embedding_signature(kb) or '-'}|{c['size']}/{c['overlap']}|{contextual}"


def record_indexing_usage(
    db: Session, kind: str, kb_id: str | None, model: str, usage: Usage, user_id: str | None = None
) -> float:
    cost = cost_of(model, usage, get_setting(db, "pricing") or {}) or 0.0
    db.add(
        UsageRecord(
            kind=kind,
            kb_id=kb_id,
            user_id=user_id,
            model=model,
            input_tokens=usage.input_tokens + usage.cache_read_tokens + usage.cache_write_tokens,
            output_tokens=usage.output_tokens,
            cost_usd=cost,
        )
    )
    db.commit()
    return cost


def db_usage_sink(db: Session, kind: str, kb_id: str | None, user_id: str | None = None) -> UsageSink:
    return lambda model, usage: record_indexing_usage(db, kind, kb_id, model, usage, user_id)


async def embed_texts(
    db: Session,
    kb: KnowledgeBase,
    texts: list[str],
    input_type: str,
    sink: UsageSink,
    room: Room | None = None,
) -> list[bytes]:
    emb = kb.embedding or {}
    embedder = EMBEDDERS.get(emb.get("provider", ""))
    if embedder is None:
        raise ProviderError(f"Unknown embedding provider '{emb.get('provider')}'")
    api_key, base_url = resolve_key(db, embedder.id, emb.get("credential_id"), room, f"knowledge base '{kb.name}'")
    packed: list[bytes] = []
    for start in range(0, len(texts), embedder.batch_size):
        batch = texts[start : start + embedder.batch_size]
        result = await embedder.embed(batch, emb["model"], input_type, api_key, base_url)  # type: ignore[arg-type]
        if len(result.vectors) != len(batch):
            raise ProviderError(f"{embedder.label}: expected {len(batch)} vectors, got {len(result.vectors)}")
        sink(emb["model"], Usage(input_tokens=result.tokens))
        packed.extend(vectors.pack(v) for v in result.vectors)
    return packed


def chunk_index_text(chunk_text: str, context: str) -> str:
    """What gets embedded: the situating context (if any) followed by the chunk."""
    return f"{context}\n\n{chunk_text}" if context else chunk_text


# --- search ---------------------------------------------------------------------------


@dataclass
class Hit:
    chunk_id: int
    kb_id: str
    kb_name: str
    document_id: str | None
    filename: str | None
    text: str
    context: str
    meta: dict
    score: float
    sources: list[str] = field(default_factory=list)  # "keyword" / "semantic"
    created_at: str = ""


def fts_query(query: str) -> str | None:
    """Tolerant FTS5 query: OR of the words; long words match by prefix (crude stemming for Czech)."""
    words = [w for w in re.findall(r"\w+", query.lower()) if len(w) >= 2]
    if not words:
        return None
    terms = []
    for w in dict.fromkeys(words):
        terms.append(f'"{w[: max(4, len(w) - 2)]}"*' if len(w) > 5 else f'"{w}"')
    return " OR ".join(terms)


def keyword_search(db: Session, kb_ids: list[str], query: str, limit: int) -> list[int]:
    match = fts_query(query)
    if not match or not kb_ids:
        return []
    placeholders = ", ".join(f":kb{i}" for i in range(len(kb_ids)))
    rows = db.execute(
        text(
            "SELECT c.id FROM kb_chunks_fts JOIN kb_chunks c ON c.id = kb_chunks_fts.rowid "
            f"WHERE kb_chunks_fts MATCH :q AND c.kb_id IN ({placeholders}) "
            "ORDER BY bm25(kb_chunks_fts) LIMIT :n"
        ),
        {"q": match, "n": limit, **{f"kb{i}": k for i, k in enumerate(kb_ids)}},
    ).all()
    return [r[0] for r in rows]


async def search(
    db: Session,
    kbs: list[KnowledgeBase],
    query: str,
    top_k: int,
    sink: UsageSink,
    room: Room | None = None,
) -> list[Hit]:
    """Hybrid search: keyword (BM25) everywhere + semantic in KBs with embeddings, fused with RRF."""
    pool = max(top_k * 4, 20)
    ranked: dict[int, float] = {}
    sources: dict[int, set[str]] = {}

    def fuse(ids: list[int], source: str) -> None:
        for rank, chunk_id in enumerate(ids):
            ranked[chunk_id] = ranked.get(chunk_id, 0.0) + 1.0 / (RRF_K + rank + 1)
            sources.setdefault(chunk_id, set()).add(source)

    fuse(keyword_search(db, [kb.id for kb in kbs], query, pool), "keyword")

    query_vectors: dict[str, list[float]] = {}
    for kb in kbs:
        signature = embedding_signature(kb)
        if signature is None or not query.strip():
            continue
        if signature not in query_vectors:
            packed = await embed_texts(db, kb, [query], "query", sink, room)
            query_vectors[signature] = list(vectors.np.frombuffer(packed[0], dtype=vectors.np.float32))
        fuse([cid for cid, _ in vectors.nearest(db, kb.id, signature, query_vectors[signature], pool)], "semantic")

    best = sorted(ranked.items(), key=lambda x: -x[1])[:top_k]
    if not best:
        return []
    chunks = {c.id: c for c in db.query(KBChunk).filter(KBChunk.id.in_([cid for cid, _ in best]))}
    names = {kb.id: kb.name for kb in kbs}
    doc_ids = {c.document_id for c in chunks.values() if c.document_id}
    files = {d.id: d.filename for d in db.query(KBDocument).filter(KBDocument.id.in_(doc_ids))} if doc_ids else {}
    hits = []
    for chunk_id, score in best:
        c = chunks.get(chunk_id)
        if c is None:
            continue
        hits.append(
            Hit(
                chunk_id=c.id,
                kb_id=c.kb_id,
                kb_name=names.get(c.kb_id, ""),
                document_id=c.document_id,
                filename=files.get(c.document_id) if c.document_id else None,
                text=c.text,
                context=c.context,
                meta=c.meta or {},
                score=round(score, 5),
                sources=sorted(sources.get(chunk_id, [])),
                created_at=c.created_at.isoformat() if c.created_at else "",
            )
        )
    return hits


def room_kbs(db: Session, room_id: str, kinds: tuple[str, ...]) -> list[KnowledgeBase]:
    room = db.get(Room, room_id)
    if room is None:
        return []
    kbs = [db.get(KnowledgeBase, kb_id) for kb_id in room.kb_ids or []]
    return [kb for kb in kbs if kb is not None and kb.kind in kinds]


# --- memories ------------------------------------------------------------------------


async def save_memory(
    db: Session,
    kb: KnowledgeBase,
    content: str,
    tags: list[str],
    meta: dict,
    sink: UsageSink,
    room: Room | None = None,
) -> KBChunk:
    chunk = KBChunk(kb_id=kb.id, document_id=None, text=content.strip(), meta={**meta, "tags": tags})
    if embedding_signature(kb):
        chunk.embedding = (await embed_texts(db, kb, [chunk.text], "document", sink, room))[0]
        chunk.embedding_model = embedding_signature(kb)
    db.add(chunk)
    db.commit()
    return chunk


async def update_memory(
    db: Session, kb: KnowledgeBase, chunk: KBChunk, content: str, tags: list[str], sink: UsageSink
) -> KBChunk:
    chunk.text = content.strip()
    chunk.meta = {**(chunk.meta or {}), "tags": tags}
    if embedding_signature(kb):
        chunk.embedding = (await embed_texts(db, kb, [chunk.text], "document", sink))[0]
        chunk.embedding_model = embedding_signature(kb)
    db.commit()
    return chunk


def recent_memories(db: Session, kb_ids: list[str], limit: int) -> list[KBChunk]:
    return (
        db.query(KBChunk)
        .filter(KBChunk.kb_id.in_(kb_ids), KBChunk.document_id.is_(None))
        .order_by(KBChunk.created_at.desc())
        .limit(limit)
        .all()
    )
