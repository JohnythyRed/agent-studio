"""Synced sources of knowledge bases (folder, web, RSS, Google Drive) and the Google OAuth flow."""

from typing import Any
from urllib.parse import urlencode, urlparse

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import buildings
from ..access import Principal
from ..db import get_db
from ..knowledge.ingest import file_path
from ..knowledge.sync import (
    GOOGLE_AUTH_URL,
    GOOGLE_SCOPE,
    GOOGLE_TOKEN_URL,
    MIN_INTERVAL_MINUTES,
    SyncError,
    http_client,
    read_secret,
    refresh_next_sync,
    source_urls,
    sync_manager,
    sync_roots,
    validate_config,
    write_secret,
)
from ..models import KBDocument, KBSource
from ..security import read_signed_value, sign_value
from ..webhooks import is_private_url
from .auth import current, require_auth
from .knowledge import _get as get_kb
from .schemas import KBSourceIn

router = APIRouter(prefix="/api/kb", tags=["knowledge"], dependencies=[Depends(require_auth)])

OAUTH_CALLBACK = "/api/kb/oauth/google/callback"


def _out(db: Session, s: KBSource) -> dict[str, Any]:
    secret = read_secret(s)
    config = {k: v for k, v in (s.config or {}).items() if k != "allow_private"}
    docs = db.scalar(select(func.count()).select_from(KBDocument).where(KBDocument.source_id == s.id)) or 0
    return {
        "id": s.id,
        "kb_id": s.kb_id,
        "kind": s.kind,
        "name": s.name,
        "config": config,
        "interval_minutes": s.interval_minutes,
        "enabled": s.enabled,
        "status": "syncing" if sync_manager.is_running(s.id) else s.status,
        "last_error": s.last_error,
        "stats": s.stats or {},
        "last_sync_at": s.last_sync_at,
        "next_sync_at": s.next_sync_at,
        "created_at": s.created_at,
        "documents": docs,
        "has_client_secret": bool(secret.get("client_secret")),
        "connected": bool(secret.get("refresh_token")),
    }


def _source(db: Session, kb_id: str, source_id: str, p: Principal, level: str = "view") -> KBSource:
    get_kb(db, kb_id, p, level)
    s = db.get(KBSource, source_id)
    if s is None or s.kb_id != kb_id:
        raise HTTPException(404, "Source not found")
    return s


def _apply(s: KBSource, body: KBSourceIn, p: Principal) -> None:
    try:
        config = validate_config(body.kind, body.config)
    except (SyncError, ValueError, TypeError) as exc:
        raise HTTPException(400, str(exc)) from exc
    # Fetching from this machine or the local network is reserved for people who manage the app.
    private = [u for u in source_urls(body.kind, config) if is_private_url(u)]
    if private:
        if not p.server_level():
            raise HTTPException(400, f"'{private[0]}' points to a private network address")
        config["allow_private"] = True
    if body.interval_minutes and body.interval_minutes < MIN_INTERVAL_MINUTES:
        raise HTTPException(400, f"Sync at most every {MIN_INTERVAL_MINUTES} minutes")
    if s.kind and s.kind != body.kind:
        raise HTTPException(400, "The type of a source cannot be changed")
    if s.kind == "gdrive" and (s.config or {}).get("client_id") != config.get("client_id"):
        write_secret(s, {"client_secret": read_secret(s).get("client_secret")})  # another client: reconnect
    s.kind, s.name, s.config = body.kind, body.name.strip(), config
    s.interval_minutes = body.interval_minutes or None
    s.enabled = body.enabled
    if body.client_secret is not None and body.kind == "gdrive":
        write_secret(s, {**read_secret(s), "client_secret": body.client_secret.strip()})
    refresh_next_sync(s)


@router.get("/sync-info")
def sync_info(p: Principal = Depends(current)):
    p.require("knowledge", "view")
    return {"roots": [str(r) for r in sync_roots()], "oauth_callback": buildings.current().api_prefix + OAUTH_CALLBACK}


@router.get("/{kb_id}/sources")
def list_sources(kb_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    get_kb(db, kb_id, p)
    rows = db.scalars(select(KBSource).where(KBSource.kb_id == kb_id).order_by(KBSource.created_at))
    return [_out(db, s) for s in rows]


@router.post("/{kb_id}/sources", status_code=201)
async def create_source(kb_id: str, body: KBSourceIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    kb = get_kb(db, kb_id, p, "edit")
    if kb.kind == "memory":
        raise HTTPException(400, "Memory bases are filled by agents, not by synced sources")
    s = KBSource(kb_id=kb_id, kind="", user_id=p.user_id)
    _apply(s, body, p)
    db.add(s)
    db.commit()
    if s.kind != "gdrive":
        sync_manager.start(s.id)  # Drive waits for the account to be connected
    return _out(db, s)


@router.put("/{kb_id}/sources/{source_id}")
def update_source(
    kb_id: str, source_id: str, body: KBSourceIn, p: Principal = Depends(current), db: Session = Depends(get_db)
):
    s = _source(db, kb_id, source_id, p, "edit")
    _apply(s, body, p)
    db.commit()
    return _out(db, s)


@router.delete("/{kb_id}/sources/{source_id}", status_code=204)
def delete_source(
    kb_id: str,
    source_id: str,
    keep_documents: bool = False,
    p: Principal = Depends(current),
    db: Session = Depends(get_db),
):
    s = _source(db, kb_id, source_id, p, "edit")
    if sync_manager.is_running(s.id):
        raise HTTPException(409, "The source is syncing right now – try again in a moment")
    for doc in db.scalars(select(KBDocument).where(KBDocument.source_id == s.id)):
        if keep_documents:
            doc.source_id = None
        else:
            file_path(doc.kb_id, doc.id, doc.filename).unlink(missing_ok=True)
            db.delete(doc)
    db.delete(s)
    db.commit()


@router.post("/{kb_id}/sources/{source_id}/sync", status_code=202)
async def sync_now(kb_id: str, source_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    s = _source(db, kb_id, source_id, p, "edit")
    if not sync_manager.start(s.id):
        raise HTTPException(409, "The source is already syncing")
    return {"ok": True}


# --- Google OAuth ------------------------------------------------------------------------------


@router.get("/{kb_id}/sources/{source_id}/oauth/start")
def oauth_start(
    kb_id: str, source_id: str, origin: str, p: Principal = Depends(current), db: Session = Depends(get_db)
):
    s = _source(db, kb_id, source_id, p, "edit")
    if s.kind != "gdrive":
        raise HTTPException(400, "Only Google Drive sources connect an account")
    parsed = urlparse(origin)
    if parsed.scheme not in ("http", "https") or not parsed.netloc or parsed.path not in ("", "/"):
        raise HTTPException(400, "Invalid origin")
    # Each building has its own callback address (register it at Google): …/b/<building>/api/…
    redirect_uri = f"{parsed.scheme}://{parsed.netloc}{buildings.current().api_prefix}{OAUTH_CALLBACK}"
    state = sign_value("oauth", {"sid": s.id, "uid": p.user_id, "r": redirect_uri}, 900)
    query = {
        "client_id": s.config["client_id"],
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": GOOGLE_SCOPE,
        "access_type": "offline",
        "prompt": "consent",  # always hand out a refresh token
        "include_granted_scopes": "true",
        "state": state,
    }
    return {"url": f"{GOOGLE_AUTH_URL}?{urlencode(query)}", "redirect_uri": redirect_uri}


@router.get("/oauth/google/callback", include_in_schema=False)
async def oauth_callback(
    state: str,
    code: str = "",
    error: str = "",
    p: Principal = Depends(current),
    db: Session = Depends(get_db),
):
    data = read_signed_value("oauth", state)
    if data is None or data.get("uid") != p.user_id:
        raise HTTPException(400, "The authorization link expired – start again")
    s = db.get(KBSource, data["sid"])
    if s is None:
        raise HTTPException(404, "Source not found")
    get_kb(db, s.kb_id, p, "edit")
    back = f"{buildings.current().prefix}/knowledge/{s.kb_id}?tab=sources&source={s.id}"
    if error or not code:
        return RedirectResponse(f"{back}&oauth=denied", status_code=303)
    secret = read_secret(s)
    async with http_client() as http:
        resp = await http.post(
            GOOGLE_TOKEN_URL,
            data={
                "code": code,
                "client_id": s.config["client_id"],
                "client_secret": secret.get("client_secret", ""),
                "redirect_uri": data["r"],
                "grant_type": "authorization_code",
            },
        )
    token = resp.json() if resp.status_code == 200 else {}
    if not token.get("refresh_token"):
        return RedirectResponse(f"{back}&oauth=failed", status_code=303)
    write_secret(s, {**secret, "refresh_token": token["refresh_token"]})
    db.commit()
    sync_manager.start(s.id)
    return RedirectResponse(f"{back}&oauth=ok", status_code=303)
