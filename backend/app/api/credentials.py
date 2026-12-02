"""API keys. Secrets go in encrypted and never come back out."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .. import buildings
from ..access import Principal
from ..db import get_db
from ..keys import provider_info
from ..models import Agent, Credential, Room
from ..names import ensure_unique
from ..plugins import EMBEDDERS, PROVIDERS
from ..providers.base import ProviderError
from ..security import decrypt_secret, encrypt_secret, secret_hint
from .auth import current, require_auth
from .schemas import CredentialCreate, CredentialOut, CredentialTest, CredentialUpdate

router = APIRouter(prefix="/api/credentials", tags=["credentials"], dependencies=[Depends(require_auth)])


def _visible(p: Principal, cred: Credential) -> bool:
    """Global keys per the credentials permission; a room's own keys only for editors of that room."""
    if cred.room_id is None:
        return p.can("credentials", "view", cred.id)
    return p.can("rooms", "edit", cred.room_id)


def _get(db: Session, cred_id: str, p: Principal, edit: bool = False) -> Credential:
    cred = db.get(Credential, cred_id)
    if cred is None or not _visible(p, cred):
        raise HTTPException(404, "Credential not found")
    if edit and cred.room_id is None:
        p.require("credentials", "edit", cred.id)
    return cred


def _only_default(db: Session, cred: Credential) -> None:
    """One default per provider within the key's scope (its room, or the global keys)."""
    scope = Credential.room_id.is_(None) if cred.room_id is None else Credential.room_id == cred.room_id
    db.execute(
        update(Credential)
        .where(Credential.provider == cred.provider, Credential.id != cred.id, scope)
        .values(is_default=False)
    )


@router.get("", response_model=list[CredentialOut])
def list_credentials(
    room_id: str | None = None,
    scope: str | None = None,
    p: Principal = Depends(current),
    db: Session = Depends(get_db),
):
    """All keys; `room_id=` limits to one room, `scope=global` to the global keys."""
    query = select(Credential).order_by(Credential.provider, Credential.label)
    if room_id:
        query = query.where(Credential.room_id == room_id)
    elif scope == "global":
        query = query.where(Credential.room_id.is_(None))
    return [c for c in db.scalars(query) if _visible(p, c)]


def _no_keys_in_practice() -> None:
    """Practice buildings run only the free demo model: no API keys there."""
    if buildings.current().kind == "training":
        raise HTTPException(403, "API keys are not used in a practice building (it runs the demo model)")


@router.post("", response_model=CredentialOut, status_code=201)
def create_credential(body: CredentialCreate, p: Principal = Depends(current), db: Session = Depends(get_db)):
    _no_keys_in_practice()
    provider = provider_info(body.provider)
    if provider is None:
        raise HTTPException(400, f"Unknown provider '{body.provider}'")
    if provider.needs_api_key and not provider.needs_base_url and not body.secret.strip():
        raise HTTPException(400, "API key is required")
    if provider.needs_base_url and not (body.base_url or "").strip():
        raise HTTPException(400, "Base URL is required")
    if body.room_id:
        if db.get(Room, body.room_id) is None or not p.can("rooms", "edit", body.room_id):
            raise HTTPException(400, "Room not found")
    else:
        p.require("credentials", "edit")
    scope = Credential.room_id == body.room_id if body.room_id else Credential.room_id.is_(None)
    ensure_unique(db, Credential.label, body.label, scope, what="API key")
    secret = body.secret.strip()
    cred = Credential(
        room_id=body.room_id or None,
        label=body.label,
        provider=body.provider,
        base_url=(body.base_url or "").strip() or None,
        secret_enc=encrypt_secret(secret),
        hint=secret_hint(secret) if secret else "—",
        is_default=body.is_default,
    )
    db.add(cred)
    db.flush()
    if cred.is_default:
        _only_default(db, cred)
    db.commit()
    return cred


@router.patch("/{cred_id}", response_model=CredentialOut)
def update_credential(
    cred_id: str, body: CredentialUpdate, p: Principal = Depends(current), db: Session = Depends(get_db)
):
    cred = _get(db, cred_id, p, edit=True)
    if body.label is not None:
        scope = Credential.room_id == cred.room_id if cred.room_id else Credential.room_id.is_(None)
        ensure_unique(db, Credential.label, body.label, scope, exclude_id=cred.id, what="API key")
        cred.label = body.label
    if body.base_url is not None:
        cred.base_url = body.base_url.strip() or None
    if body.secret:
        cred.secret_enc = encrypt_secret(body.secret.strip())
        cred.hint = secret_hint(body.secret)
    if body.is_default is not None:
        cred.is_default = body.is_default
        if body.is_default:
            _only_default(db, cred)
    db.commit()
    return cred


@router.delete("/{cred_id}", status_code=204)
def delete_credential(cred_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    cred = _get(db, cred_id, p, edit=True)
    db.execute(update(Agent).where(Agent.credential_id == cred_id).values(credential_id=None))
    db.delete(cred)
    db.commit()


async def _test(provider_id: str, secret: str | None, base_url: str | None) -> dict:
    provider = PROVIDERS.get(provider_id)
    embedder = EMBEDDERS.get(provider_id)
    if provider is None and embedder is None:
        raise HTTPException(400, f"Unknown provider '{provider_id}'")
    try:
        if provider is not None:
            message = await provider.test_connection(secret or None, base_url or None)
        else:
            # Embedding-only provider (e.g. Voyage): embed one short text.
            assert embedder is not None
            result = await embedder.embed(["test"], embedder.models[0], "query", secret or None, base_url or None)
            message = f"OK – {embedder.models[0]}, {len(result.vectors[0])} dimensions"
    except ProviderError as exc:
        return {"ok": False, "message": str(exc)}
    return {"ok": True, "message": message}


@router.post("/test")
async def test_unsaved(body: CredentialTest, p: Principal = Depends(current)):
    _no_keys_in_practice()
    return await _test(body.provider, body.secret.strip(), body.base_url)


@router.post("/{cred_id}/test")
async def test_saved(cred_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    _no_keys_in_practice()
    cred = _get(db, cred_id, p, edit=True)
    return await _test(cred.provider, decrypt_secret(cred.secret_enc), cred.base_url)
