"""Secrets encryption, password hashing and session tokens.

API keys cannot be *hashed*: a hash is one-way and the key would be unusable
for calling the provider. They are encrypted with Fernet (AES-128-CBC + HMAC)
using a master key that never leaves this machine, and the API never returns
them - only a short hint like "sk-…a1b2".
"""

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from functools import lru_cache
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from .config import get_settings


def _key_in(folder: Path) -> str:
    key_file = folder / "secret.key"
    if key_file.exists():
        return key_file.read_text().strip()
    key = Fernet.generate_key().decode()
    key_file.write_text(key)
    os.chmod(key_file, 0o600)
    return key


@lru_cache(maxsize=256)
def _key_for(folder: str) -> str:
    settings = get_settings()
    # AGENT_STUDIO_SECRET_KEY is the key of the main building (the data root); other buildings have their own.
    if settings.secret_key.strip() and Path(folder) == settings.data_root.resolve():
        return settings.secret_key.strip()
    return _key_in(Path(folder))


def _master_key() -> str:
    """The encryption key of the current building (each building encrypts its secrets with its own key)."""
    return _key_for(str(get_settings().data_dir.resolve()))


def _root_key() -> str:
    """The installation's key (data root): signs session cookies, which are valid in all buildings."""
    return _key_for(str(get_settings().data_root.resolve()))


@lru_cache(maxsize=256)
def _fernet_for(key: str) -> Fernet:
    return Fernet(key.encode())


def _fernet() -> Fernet:
    return _fernet_for(_master_key())


def forget_keys() -> None:
    """After a restore replaced a building's secret.key."""
    _key_for.cache_clear()
    _fernet_for.cache_clear()


def encrypt_secret(plain: str) -> str:
    return _fernet().encrypt(plain.encode()).decode()


def decrypt_secret(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken as exc:
        raise ValueError("Cannot decrypt stored secret - the encryption key has changed.") from exc


def secret_hint(plain: str) -> str:
    plain = plain.strip()
    if len(plain) <= 8:
        return "…" + plain[-2:]
    return f"{plain[:3]}…{plain[-4:]}"


# --- password -----------------------------------------------------------------

_SCRYPT = {"n": 2**14, "r": 8, "p": 1}


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, dklen=32, **_SCRYPT)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(digest).decode()


def verify_password(password: str, stored: str) -> bool:
    try:
        _, salt_b64, digest_b64 = stored.split("$")
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(digest_b64)
    except ValueError:
        return False
    digest = hashlib.scrypt(password.encode(), salt=salt, dklen=32, **_SCRYPT)
    return hmac.compare_digest(digest, expected)


# --- session tokens -------------------------------------------------------------


def _signing_key() -> bytes:
    # Derived from the installation's key so sessions survive restarts and work in every building.
    return hashlib.sha256(b"session:" + _root_key().encode()).digest()


def create_session_token(user_id: str, version: int) -> str:
    """Signed cookie value naming the user; bumping the user's session_version logs them out everywhere."""
    payload = {"exp": int(time.time()) + get_settings().session_days * 86400, "uid": user_id, "v": version}
    body = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode()
    sig = hmac.new(_signing_key(), body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def read_session_token(token: str) -> tuple[str, int] | None:
    """(user id, session version) of a valid, unexpired token."""
    try:
        body, sig = token.rsplit(".", 1)
    except ValueError:
        return None
    expected = hmac.new(_signing_key(), body.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        payload = json.loads(base64.urlsafe_b64decode(body))
    except ValueError:
        return None
    if payload.get("exp", 0) < time.time() or not payload.get("uid"):
        return None
    return str(payload["uid"]), int(payload.get("v", 0))


# --- personal API tokens ----------------------------------------------------------

API_TOKEN_PREFIX = "as_"


def new_api_token() -> str:
    return API_TOKEN_PREFIX + secrets.token_urlsafe(32)


def hash_api_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# --- short-lived signed values (OAuth state) -------------------------------------------


def sign_value(purpose: str, data: dict, ttl_seconds: int) -> str:
    payload = {**data, "exp": int(time.time()) + ttl_seconds}
    body = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode()
    key = hashlib.sha256(f"{purpose}:".encode() + _master_key().encode()).digest()
    return f"{body}.{hmac.new(key, body.encode(), hashlib.sha256).hexdigest()}"


def read_signed_value(purpose: str, token: str) -> dict | None:
    try:
        body, sig = token.rsplit(".", 1)
        key = hashlib.sha256(f"{purpose}:".encode() + _master_key().encode()).digest()
        if not hmac.compare_digest(sig, hmac.new(key, body.encode(), hashlib.sha256).hexdigest()):
            return None
        payload = json.loads(base64.urlsafe_b64decode(body))
    except (ValueError, TypeError):
        return None
    return payload if payload.get("exp", 0) >= time.time() else None
