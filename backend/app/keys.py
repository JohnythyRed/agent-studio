"""Finds the API key (and base URL) to use for a chat or embedding provider."""

import os

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Credential, Room
from .plugins import EMBEDDERS, PROVIDERS
from .security import decrypt_secret


class MissingCredential(Exception):
    pass


def provider_info(provider_id: str):
    """Chat provider or embedder registered under this id (credentials are shared between them)."""
    return PROVIDERS.get(provider_id) or EMBEDDERS.get(provider_id)


def _pick(db: Session, provider_id: str, scope) -> Credential | None:
    return db.scalars(
        select(Credential)
        .where(Credential.provider == provider_id, scope)
        .order_by(Credential.is_default.desc(), Credential.created_at)
    ).first()


def resolve_key(
    db: Session, provider_id: str, explicit_id: str | None, room: Room | None, who: str
) -> tuple[str | None, str | None]:
    """Explicit key → the room's key → a global key → environment variable.

    Within the room and within the global keys, the default key wins, otherwise the oldest one.
    """
    info = provider_info(provider_id)
    if info is None:
        raise MissingCredential(f"Unknown provider '{provider_id}'")
    if not info.needs_api_key and not info.needs_base_url:
        return None, None

    cred: Credential | None = db.get(Credential, explicit_id) if explicit_id else None
    if cred is None and room is not None:
        cred = _pick(db, provider_id, Credential.room_id == room.id)
    if cred is None:
        cred = _pick(db, provider_id, Credential.room_id.is_(None))
    if cred is not None:
        return decrypt_secret(cred.secret_enc), cred.base_url
    if info.env_var and os.environ.get(info.env_var):
        return os.environ[info.env_var], None
    raise MissingCredential(
        f"No API key for {info.label} ({who}). Add one under Keys, or attach it to the room or the agent."
    )
