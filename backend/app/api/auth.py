"""Login (username + password, signed session cookie) and personal API tokens (Authorization: Bearer).

Every protected endpoint acts as one user: `current()` resolves the session or token to a Principal,
and the endpoint checks that principal's permissions (see access.py). An API token is exactly as
powerful as its user - never more.
"""

import asyncio
import time
from datetime import UTC, datetime

from fastapi import APIRouter, Cookie, Depends, Header, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit, buildings
from ..access import AREA_LABELS, AREAS, Principal, chat_allowed, principal_for
from ..accounts import (
    account_by_username,
    add_member,
    any_accounts,
    create_account,
    get_account,
    memberships,
    mirror,
    touch_login,
)
from ..alpha_db import Account, AlphaSession
from ..alpha_db import record as alpha_record
from ..db import get_db
from ..models import ApiToken, User
from ..security import (
    API_TOKEN_PREFIX,
    create_session_token,
    hash_api_token,
    hash_password,
    read_session_token,
    verify_password,
)
from .schemas import LoginIn, MeUpdate, PasswordChange, SetupIn

COOKIE = "agent_studio_session"
ADMIN_ROLE = "admin"

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _set_cookie(response: Response, account: Account) -> None:
    response.set_cookie(
        COOKIE,
        create_session_token(account.id, account.session_version),
        httponly=True,
        samesite="lax",
        path="/",
        max_age=60 * 60 * 24 * 30,
    )


def _aware(value: datetime | None) -> datetime | None:
    return value.replace(tzinfo=UTC) if value is not None and value.tzinfo is None else value


def session_account(cookie: str | None) -> Account | None:
    """The account of a valid session cookie (works in every building)."""
    if not cookie or not (data := read_session_token(cookie)):
        return None
    account = get_account(data[0])
    if account is None or not account.active or account.session_version != data[1]:
        return None
    return account


# Alpha administrators entering a building are recorded – at most once an hour per building.
_entered: dict[tuple[str, str], float] = {}


def _alpha_entry(db: Session, account: Account) -> User | None:
    building = buildings.current()
    user = db.get(User, account.id)
    if user is None:
        user = add_member(account, ADMIN_ROLE, via_alpha=True)
        user = db.get(User, account.id)
    key = (account.id, building.id)
    if time.monotonic() - _entered.get(key, -1e9) > 3600:
        _entered[key] = time.monotonic()
        alpha_record("building:enter", account, building.id, building.name)
        audit.record("alpha:enter", user_id=account.id, username=account.username, source="alpha")
    return user


def resolve_user(
    db: Session, cookie: str | None, authorization: str | None
) -> tuple[User | None, bool, Account | None]:
    """(member, via API token, account) for a request; member is None without access to this building."""
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
        if not token.startswith(API_TOKEN_PREFIX):
            return None, True, None
        row = db.scalar(select(ApiToken).where(ApiToken.token_hash == hash_api_token(token)))
        if row is None or row.revoked_at or (row.expires_at and _aware(row.expires_at) < datetime.now(UTC)):
            return None, True, None
        user = db.get(User, row.user_id)
        account = get_account(row.user_id)
        if user is None or not user.active or account is None or not account.active:
            return None, True, None
        row.last_used_at = datetime.now(UTC)
        db.commit()
        db.info["token_name"] = row.name
        return user, True, account
    account = session_account(cookie)
    if account is None:
        return None, False, None
    user = db.get(User, account.id)
    if (user is None or not user.active) and account.is_alpha:
        user = _alpha_entry(db, account)
    elif user is not None and user.via_alpha and account.is_alpha:
        _alpha_entry(db, account)
    if user is None or not user.active:
        return None, False, account
    return user, False, account


def current(
    request: Request,
    db: Session = Depends(get_db),
    agent_studio_session: str | None = Cookie(default=None),
    authorization: str | None = Header(default=None),
) -> Principal:
    """The acting user. FastAPI caches it per request, so routers and endpoints can both depend on it."""
    user, via_token, account = resolve_user(db, agent_studio_session, authorization)
    if user is None:
        if not via_token and not any_accounts():
            raise HTTPException(401, "setup_required")
        if account is not None:
            raise HTTPException(403, "no_building_access")
        raise HTTPException(401, "not_authenticated")
    if account.must_change_password and not via_token:
        raise HTTPException(403, "password_change_required")
    building = buildings.current()
    if not account.is_alpha:
        if building.status != "active":
            raise HTTPException(403, "building_archived")
        if building.expires_at and _aware(building.expires_at) < datetime.now(UTC):
            raise HTTPException(403, "building_expired")
    principal = principal_for(user)
    if principal.chat_only:
        route = getattr(request.scope.get("route"), "path", None) or request.url.path
        if not chat_allowed(request.method, route):
            raise HTTPException(403, "chat_only")
    principal.via_token = via_token
    principal.token_name = db.info.get("token_name", "") if via_token else ""
    principal.is_alpha = account.is_alpha
    principal.trusted_building = building.trusted
    db.info["user_id"] = user.id  # e.g. the author of agent versions
    request.state.principal = principal
    return principal


# Kept as the router-level guard; endpoints take `p: Principal = Depends(current)` for checks.
require_auth = current


def building_out(b: buildings.Building) -> dict:
    return {
        "id": b.id,
        "slug": b.slug,
        "name": b.name,
        "kind": b.kind,
        "status": b.status,
        "trusted": b.trusted,
        "prefix": b.prefix,
        "expires_at": b.expires_at,
    }


def user_out(user: User, p: Principal | None = None, account: Account | None = None) -> dict:
    principal = p or principal_for(user)
    account = account or get_account(user.id)
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "language": account.language if account else user.language,
        "must_change_password": bool(account and account.must_change_password),
        "role": {
            "id": user.role.id,
            "name": user.role.name,
            "is_admin": user.role.is_admin,
            "chat_only": user.role.chat_only,
        },
        "is_admin": principal.is_admin,
        # Only the simple chat (/chat): the designer UI is hidden and its API refused.
        "chat_only": principal.chat_only,
        "is_alpha": bool(account and account.is_alpha),
        "rules": principal.rules,
        "building": building_out(buildings.current()),
    }


def account_out(account: Account) -> dict:
    return {
        "id": account.id,
        "username": account.username,
        "display_name": account.display_name,
        "language": account.language,
        "theme": account.theme or "auto",
        "is_alpha": account.is_alpha,
        "must_change_password": account.must_change_password,
        "buildings": [
            {**building_out(m["building"]), "role": m["role"], "is_admin": m["is_admin"], "via_alpha": m["via_alpha"]}
            for m in memberships(account.id, include_archived=account.is_alpha)
        ],
    }


@router.get("/status")
def status(
    db: Session = Depends(get_db),
    agent_studio_session: str | None = Cookie(default=None),
    authorization: str | None = Header(default=None),
):
    """Who is logged in, and whether they may enter the building of this address."""
    user, _, account = resolve_user(db, agent_studio_session, authorization)
    return {
        "setup_required": not any_accounts(),
        "authenticated": account is not None,
        "user": user_out(user, account=account) if user else None,
        "account": account_out(account) if account else None,
        "building": building_out(buildings.current()),
        "language": account.language if account else None,
    }


@router.get("/areas")
def areas():
    """Permission areas with their levels, for the role editor."""
    return [
        {"area": a, "levels": list(levels), "itemized": itemized, "label": AREA_LABELS[a]}
        for a, (levels, itemized) in AREAS.items()
    ]


@router.post("/setup")
def setup(body: SetupIn, response: Response):
    """First start: the first account is the alpha administrator and administrator of the main building."""
    if any_accounts():
        raise HTTPException(409, "already_set_up")
    account = create_account(
        body.username, body.password, display_name=body.display_name, language=body.language, is_alpha=True
    )
    with buildings.use(buildings.main()):
        user = add_member(account, ADMIN_ROLE)
        touch_login(account.id)
        out = user_out(user, account=account)
    _set_cookie(response, account)
    return {"ok": True, "user": out}


@router.post("/login")
async def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    account = account_by_username(body.username)
    audit.note(request, username=body.username.strip().lower()[:100], user_id=account.id if account else None)
    if account is None or not account.active or not verify_password(body.password, account.password_hash):
        await asyncio.sleep(0.5)  # slows down guessing
        raise HTTPException(401, "wrong_password")
    touch_login(account.id)
    user = db.get(User, account.id)
    if user is not None:
        user.last_login_at = datetime.now(UTC)
        db.commit()
    _set_cookie(response, account)
    return {"ok": True, "account": account_out(account)}


@router.post("/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.post("/password")
def change_password(
    body: PasswordChange,
    response: Response,
    agent_studio_session: str | None = Cookie(default=None),
):
    """Changes the account's password (for all buildings); other sessions end."""
    account = session_account(agent_studio_session)
    if account is None:
        raise HTTPException(401, "not_authenticated")
    if not verify_password(body.current, account.password_hash):
        raise HTTPException(400, "wrong_password")
    with AlphaSession() as adb:
        row = adb.get(Account, account.id)
        row.password_hash = hash_password(body.new)
        row.must_change_password = False
        row.session_version += 1  # other sessions end; this one gets a fresh cookie
        adb.commit()
        account = row
    _set_cookie(response, account)
    return {"ok": True}


@router.get("/me")
def me(p: Principal = Depends(current), db: Session = Depends(get_db)):
    return user_out(db.get(User, p.user_id), p)


@router.patch("/me")
def update_me(body: MeUpdate, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """Display name and language belong to the account (all buildings)."""
    with AlphaSession() as adb:
        account = adb.get(Account, p.user_id)
        if body.display_name is not None:
            account.display_name = body.display_name
        if body.language is not None:
            account.language = body.language
        adb.commit()
    mirror(account)
    db.expire_all()
    return user_out(db.get(User, p.user_id), p, account)
