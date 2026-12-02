"""Single sign-on through an OpenID Connect provider (the homelab's Authentik).

Flow (authorization code + PKCE):
  GET /api/auth/sso                -> is SSO configured, and the button label (public)
  GET /api/auth/oidc/start?next=…  -> redirect to the provider's login
  GET /api/auth/oidc/callback      -> code -> tokens -> userinfo -> the account with the same username
                                      gets the normal session cookie, then back to `next`

Accounts are never created here: the provider's `preferred_username` must match an existing, active
account (people from outside keep logging in with username + password). Settings (env, see config.py):
AGENT_STUDIO_OIDC_ISSUER, AGENT_STUDIO_OIDC_CLIENT_ID, AGENT_STUDIO_OIDC_CLIENT_SECRET, AGENT_STUDIO_PUBLIC_URL.
"""

import base64
import hashlib
import secrets
import time
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse

from .. import audit
from ..accounts import account_by_username, touch_login
from ..config import get_settings
from .auth import _set_cookie

router = APIRouter(prefix="/api/auth", tags=["auth"])

STATE_TTL = 600  # seconds a login may take at the provider
_pending: dict[str, dict] = {}  # state -> {verifier, nonce, next, at}
_discovery: dict = {"at": 0.0, "doc": None}


def enabled() -> bool:
    s = get_settings()
    return bool(s.oidc_issuer and s.oidc_client_id and s.oidc_client_secret and s.public_url)


async def _config() -> dict:
    """The provider's endpoints (.well-known), cached for an hour."""
    if _discovery["doc"] is None or time.monotonic() - _discovery["at"] > 3600:
        url = get_settings().oidc_issuer.rstrip("/") + "/.well-known/openid-configuration"
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.get(url)
            r.raise_for_status()
            _discovery.update(doc=r.json(), at=time.monotonic())
    return _discovery["doc"]


def _redirect_uri() -> str:
    return get_settings().public_url.rstrip("/") + "/api/auth/oidc/callback"


def _safe_next(value: str | None) -> str:
    """Only paths on this site (no //host or scheme) – never an open redirect."""
    if not value or not value.startswith("/") or value.startswith("//") or "\\" in value:
        return "/"
    return value[:500]


def _fail(reason: str, next_path: str = "/") -> RedirectResponse:
    sep = "&" if "?" in next_path else "?"
    return RedirectResponse(f"{next_path}{sep}sso_error={reason}", status_code=303)


def _cleanup() -> None:
    now = time.monotonic()
    for k in [k for k, v in _pending.items() if now - v["at"] > STATE_TTL]:
        _pending.pop(k, None)


@router.get("/sso")
def sso_info():
    return {"enabled": enabled(), "label": get_settings().oidc_label}


@router.get("/oidc/start")
async def oidc_start(next: str | None = None):
    if not enabled():
        return _fail("disabled")
    try:
        cfg = await _config()
    except httpx.HTTPError:
        return _fail("provider_unreachable", _safe_next(next))
    _cleanup()
    state = secrets.token_urlsafe(24)
    verifier = secrets.token_urlsafe(48)
    nonce = secrets.token_urlsafe(16)
    _pending[state] = {"verifier": verifier, "nonce": nonce, "next": _safe_next(next), "at": time.monotonic()}
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    params = {
        "response_type": "code",
        "client_id": get_settings().oidc_client_id,
        "redirect_uri": _redirect_uri(),
        "scope": "openid profile email",
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    return RedirectResponse(f"{cfg['authorization_endpoint']}?{urlencode(params)}", status_code=303)


@router.get("/oidc/callback")
async def oidc_callback(request: Request, code: str | None = None, state: str | None = None, error: str | None = None):
    pending = _pending.pop(state or "", None)
    if pending is None or time.monotonic() - pending["at"] > STATE_TTL:
        return _fail("expired")
    next_path = pending["next"]
    if error or not code:
        return _fail("cancelled", next_path)
    s = get_settings()
    try:
        cfg = await _config()
        async with httpx.AsyncClient(timeout=15) as client:
            tok = await client.post(
                cfg["token_endpoint"],
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": _redirect_uri(),
                    "code_verifier": pending["verifier"],
                    "client_id": s.oidc_client_id,
                    "client_secret": s.oidc_client_secret,
                },
            )
            tok.raise_for_status()
            access = tok.json()["access_token"]
            info = await client.get(cfg["userinfo_endpoint"], headers={"Authorization": f"Bearer {access}"})
            info.raise_for_status()
            claims = info.json()
    except (httpx.HTTPError, KeyError, ValueError):
        return _fail("provider_error", next_path)
    username = str(claims.get("preferred_username") or "")
    account = account_by_username(username) if username else None
    if account is None or not account.active:
        audit.record("auth:sso_refused", source="sso", username=username, ip=request.client.host if request.client else "")
        return _fail("no_account", next_path)
    touch_login(account.id)
    audit.record("auth:sso_login", source="sso", user_id=account.id, username=account.username,
                 ip=request.client.host if request.client else "")
    response = RedirectResponse(next_path, status_code=303)
    _set_cookie(response, account)
    return response
