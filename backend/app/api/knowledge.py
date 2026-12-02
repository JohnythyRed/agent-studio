"""Knowledge bases: documents, RAG spaces and agent memories."""

import hashlib
from collections import Counter

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..access import Principal
from ..db import get_db
from ..keys import MissingCredential
from ..knowledge.extract import SUPPORTED
from ..knowledge.ingest import file_path, ingest_manager, reembed_memories
from ..knowledge.service import (
    db_usage_sink,
    embedding_signature,
    index_signature,
    recent_memories,
    save_memory,
    search,
    update_memory,
)
from ..models import Credential, KBChunk, KBDocument, KnowledgeBase, Room
from ..names import check_capacity, ensure_unique
from ..plugins import EMBEDDERS, PROVIDERS
from ..providers.base import ProviderError
from .auth import current, require_auth
from .schemas import KBDocumentOut, KnowledgeBaseIn, KnowledgeBaseOut, MemoryIn, SearchIn

router = APIRouter(prefix="/api/kb", tags=["knowledge"], dependencies=[Depends(require_auth)])

MAX_UPLOAD_BYTES = 50 * 1024 * 1024


def _get(db: Session, kb_id: str, p: Principal, level: str = "view") -> KnowledgeBase:
    kb = db.get(KnowledgeBase, kb_id)
    if kb is None or not p.can("knowledge", "view", kb_id):
        raise HTTPException(404, "Knowledge base not found")
    p.require("knowledge", level, kb_id)
    return kb


def _doc_out(doc: KBDocument, signature: str) -> KBDocumentOut:
    out = KBDocumentOut.model_validate(doc)
    meta = doc.meta or {}
    out.pages = meta.get("pages")
    out.chars = meta.get("chars", 0)
    out.stale = doc.status == "ready" and meta.get("index_signature") != signature
    return out


def _out(db: Session, kb: KnowledgeBase) -> KnowledgeBaseOut:
    docs = db.scalars(select(KBDocument).where(KBDocument.kb_id == kb.id)).all()
    signature = index_signature(kb)
    chunks = db.scalar(select(func.count()).select_from(KBChunk).where(KBChunk.kb_id == kb.id)) or 0
    if kb.kind == "memory":
        # Memories embedded with another model than the current one (or not embedded yet).
        emb = embedding_signature(kb)
        stale = 0
        if emb:
            stale = db.scalar(
                select(func.count())
                .select_from(KBChunk)
                .where(KBChunk.kb_id == kb.id, (KBChunk.embedding_model.is_(None)) | (KBChunk.embedding_model != emb))
            )
    else:
        stale = sum(1 for d in docs if d.status == "ready" and (d.meta or {}).get("index_signature") != signature)
    rooms = [r.id for r in db.scalars(select(Room)) if kb.id in (r.kb_ids or [])]
    return KnowledgeBaseOut(
        id=kb.id,
        name=kb.name,
        description=kb.description,
        kind=kb.kind,
        embedding=kb.embedding or {},
        chunking=kb.chunking or {},
        contextual=kb.contextual or {},
        created_at=kb.created_at,
        updated_at=kb.updated_at,
        documents=len(docs),
        documents_by_status=dict(Counter(d.status for d in docs)),
        chunks=chunks,
        stale=stale or 0,
        size_bytes=sum(d.size for d in docs),
        room_ids=rooms,
    )


def _validate(db: Session, body: KnowledgeBaseIn, p: Principal, current_kb: KnowledgeBase | None = None) -> None:
    if body.kind == "vector" and body.embedding is None:
        raise HTTPException(400, "A RAG space needs an embedding model")
    for cfg, registry, what in (
        (body.embedding, EMBEDDERS, "embedding provider"),
        (body.contextual if body.contextual.enabled else None, PROVIDERS, "provider for contextual chunks"),
    ):
        if cfg is None:
            continue
        if cfg.provider not in registry:
            raise HTTPException(400, f"Unknown {what} '{cfg.provider}'")
        if not cfg.model:
            raise HTTPException(400, f"Choose a model for the {what}")
        if cfg.credential_id:
            cred = db.get(Credential, cfg.credential_id)
            # Knowledge bases are not tied to a room, so they use global keys.
            if cred is None or cred.room_id is not None:
                raise HTTPException(400, "Knowledge bases can only use global API keys")
            kept = current_kb is not None and cfg.credential_id in {
                (current_kb.embedding or {}).get("credential_id"),
                (current_kb.contextual or {}).get("credential_id"),
            }
            if not kept and not p.can("credentials", "view", cred.id):
                raise HTTPException(400, "Knowledge bases can only use global API keys")


def _apply(kb: KnowledgeBase, body: KnowledgeBaseIn) -> None:
    kb.name = body.name
    kb.description = body.description
    kb.kind = body.kind
    kb.embedding = body.embedding.model_dump() if body.embedding and body.kind != "documents" else {}
    kb.chunking = body.chunking.model_dump()
    kb.contextual = body.contextual.model_dump() if body.kind == "vector" else {"enabled": False}


@router.get("", response_model=list[KnowledgeBaseOut])
def list_kbs(p: Principal = Depends(current), db: Session = Depends(get_db)):
    kbs = db.scalars(select(KnowledgeBase).order_by(KnowledgeBase.name))
    return [_out(db, kb) for kb in kbs if p.can("knowledge", "view", kb.id)]


@router.post("", response_model=KnowledgeBaseOut, status_code=201)
def create_kb(body: KnowledgeBaseIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    p.require("knowledge", "edit")
    check_capacity(db, "max_kbs")
    ensure_unique(db, KnowledgeBase.name, body.name, what="knowledge base")
    _validate(db, body, p)
    kb = KnowledgeBase()
    _apply(kb, body)
    db.add(kb)
    db.commit()
    return _out(db, kb)


@router.get("/{kb_id}", response_model=KnowledgeBaseOut)
def get_kb(kb_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    return _out(db, _get(db, kb_id, p))


@router.put("/{kb_id}", response_model=KnowledgeBaseOut)
def update_kb(kb_id: str, body: KnowledgeBaseIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    kb = _get(db, kb_id, p, "edit")
    if body.kind != kb.kind:
        raise HTTPException(400, "The kind of a knowledge base cannot be changed")
    ensure_unique(db, KnowledgeBase.name, body.name, exclude_id=kb.id, what="knowledge base")
    _validate(db, body, p, kb)
    _apply(kb, body)
    db.commit()
    return _out(db, kb)


@router.delete("/{kb_id}", status_code=204)
def delete_kb(kb_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    kb = _get(db, kb_id, p, "edit")
    for room in db.scalars(select(Room)):
        if kb_id in (room.kb_ids or []):
            room.kb_ids = [k for k in room.kb_ids if k != kb_id]
    for doc in db.scalars(select(KBDocument).where(KBDocument.kb_id == kb_id)):
        file_path(kb_id, doc.id, doc.filename).unlink(missing_ok=True)
    db.delete(kb)
    db.commit()


@router.post("/{kb_id}/reindex")
async def reindex(kb_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """Re-process everything with the current settings (after changing the model or chunking)."""
    kb = _get(db, kb_id, p, "edit")
    if kb.kind == "memory":
        try:
            count = await reembed_memories(kb_id)
        except (ProviderError, MissingCredential) as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"memories": count}
    docs = db.scalars(select(KBDocument).where(KBDocument.kb_id == kb_id)).all()
    for doc in docs:
        doc.status, doc.progress, doc.error = "pending", 0.0, None
    db.commit()
    for doc in docs:
        ingest_manager.enqueue(doc.id)
    return {"documents": len(docs)}


@router.post("/{kb_id}/search")
async def test_search(kb_id: str, body: SearchIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    kb = _get(db, kb_id, p)
    try:
        hits = await search(db, [kb], body.query, body.top_k, db_usage_sink(db, "embedding", kb.id, p.user_id))
    except (ProviderError, MissingCredential) as exc:
        raise HTTPException(400, str(exc)) from exc
    return [h.__dict__ for h in hits]


# --- documents ----------------------------------------------------------------------


@router.get("/{kb_id}/documents", response_model=list[KBDocumentOut])
def list_documents(kb_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    kb = _get(db, kb_id, p)
    signature = index_signature(kb)
    docs = db.scalars(select(KBDocument).where(KBDocument.kb_id == kb_id).order_by(KBDocument.created_at.desc()))
    return [_doc_out(d, signature) for d in docs]


@router.post("/{kb_id}/documents", status_code=201)
async def upload_documents(
    kb_id: str, files: list[UploadFile], p: Principal = Depends(current), db: Session = Depends(get_db)
):
    kb = _get(db, kb_id, p, "edit")
    if kb.kind == "memory":
        raise HTTPException(400, "Memory bases are filled by agents (or by adding notes), not by files")
    results = []
    for upload in files:
        name = upload.filename or "document"
        ext = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
        if ext not in SUPPORTED:
            results.append({"filename": name, "status": "rejected", "error": f"Unsupported type '{ext}'"})
            continue
        try:
            check_capacity(db, "max_kb_docs")
        except HTTPException as exc:
            results.append({"filename": name, "status": "rejected", "error": exc.detail})
            continue
        data = await upload.read()
        if len(data) > MAX_UPLOAD_BYTES:
            results.append({"filename": name, "status": "rejected", "error": "File is larger than 50 MB"})
            continue
        digest = hashlib.sha256(data).hexdigest()
        existing = db.scalar(select(KBDocument).where(KBDocument.kb_id == kb_id, KBDocument.sha256 == digest))
        if existing is not None:
            results.append({"filename": name, "status": "duplicate", "document_id": existing.id})
            continue
        doc = KBDocument(kb_id=kb_id, filename=name, mime=upload.content_type or "", size=len(data), sha256=digest)
        db.add(doc)
        db.flush()
        file_path(kb_id, doc.id, name).write_bytes(data)
        db.commit()
        ingest_manager.enqueue(doc.id)
        results.append({"filename": name, "status": "queued", "document_id": doc.id})
    return results


def _doc(db: Session, kb_id: str, doc_id: str, p: Principal, level: str = "view") -> KBDocument:
    _get(db, kb_id, p, level)
    doc = db.get(KBDocument, doc_id)
    if doc is None or doc.kb_id != kb_id:
        raise HTTPException(404, "Document not found")
    return doc


@router.get("/{kb_id}/documents/{doc_id}")
def get_document(kb_id: str, doc_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    doc = _doc(db, kb_id, doc_id, p)
    chunks = db.scalars(select(KBChunk).where(KBChunk.document_id == doc_id).order_by(KBChunk.position)).all()
    return {
        "document": _doc_out(doc, index_signature(_get(db, kb_id, p))),
        "text": doc.text[:200_000],
        "chunks": [{"id": c.id, "text": c.text, "context": c.context, "meta": c.meta} for c in chunks[:500]],
    }


@router.post("/{kb_id}/documents/{doc_id}/retry")
def retry_document(kb_id: str, doc_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    doc = _doc(db, kb_id, doc_id, p, "edit")
    doc.status, doc.progress, doc.error = "pending", 0.0, None
    db.commit()
    ingest_manager.enqueue(doc.id)
    return {"ok": True}


@router.delete("/{kb_id}/documents/{doc_id}", status_code=204)
def delete_document(kb_id: str, doc_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    doc = _doc(db, kb_id, doc_id, p, "edit")
    file_path(kb_id, doc.id, doc.filename).unlink(missing_ok=True)
    db.delete(doc)
    db.commit()


# --- memories -------------------------------------------------------------------------


def _memory_kb(db: Session, kb_id: str, p: Principal, level: str = "view") -> KnowledgeBase:
    kb = _get(db, kb_id, p, level)
    if kb.kind != "memory":
        raise HTTPException(400, "Not a memory base")
    return kb


def _memory_out(c: KBChunk) -> dict:
    return {"id": c.id, "content": c.text, "meta": c.meta or {}, "created_at": c.created_at, "updated_at": c.updated_at}


@router.get("/{kb_id}/memories")
def list_memories(kb_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    _memory_kb(db, kb_id, p)
    return [_memory_out(c) for c in recent_memories(db, [kb_id], 1000)]


@router.post("/{kb_id}/memories", status_code=201)
async def add_memory(kb_id: str, body: MemoryIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    kb = _memory_kb(db, kb_id, p, "edit")
    try:
        chunk = await save_memory(
            db, kb, body.content, body.tags, {"agent": None}, db_usage_sink(db, "embedding", kb_id, p.user_id)
        )
    except (ProviderError, MissingCredential) as exc:
        raise HTTPException(400, str(exc)) from exc
    return _memory_out(chunk)


def _memory(db: Session, kb_id: str, memory_id: int) -> KBChunk:
    chunk = db.get(KBChunk, memory_id)
    if chunk is None or chunk.kb_id != kb_id or chunk.document_id is not None:
        raise HTTPException(404, "Memory not found")
    return chunk


@router.put("/{kb_id}/memories/{memory_id}")
async def edit_memory(
    kb_id: str, memory_id: int, body: MemoryIn, p: Principal = Depends(current), db: Session = Depends(get_db)
):
    kb = _memory_kb(db, kb_id, p, "edit")
    chunk = _memory(db, kb_id, memory_id)
    try:
        await update_memory(db, kb, chunk, body.content, body.tags, db_usage_sink(db, "embedding", kb_id, p.user_id))
    except (ProviderError, MissingCredential) as exc:
        raise HTTPException(400, str(exc)) from exc
    return _memory_out(chunk)


@router.delete("/{kb_id}/memories/{memory_id}", status_code=204)
def delete_memory(kb_id: str, memory_id: int, p: Principal = Depends(current), db: Session = Depends(get_db)):
    _memory_kb(db, kb_id, p, "edit")
    db.delete(_memory(db, kb_id, memory_id))
    db.commit()
