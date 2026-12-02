"""Users, roles and personal API tokens.

Nobody can hand out more than they have: roles and role assignments are checked with
Principal.covers(), the administrator role can only be granted by administrators, and the last
active administrator cannot be removed or demoted.
"""

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import buildings
from ..access import Principal, normalize_rules
from ..accounts import account_by_username, add_member, create_account, get_account, memberships, mirror
from ..alpha_db import Account, AlphaSession
from ..db import get_db
from ..models import ApiToken, Role, User
from ..names import ensure_unique
from ..security import hash_api_token, hash_password, new_api_token
from .auth import current, user_out
from .schemas import RoleIn, TokenIn, UserIn

# The built-in role of end users of the simple chat (migration 0036): its rules can be edited, it stays chat-only.
USER_ROLE = "user"

router = APIRouter(prefix="/api", tags=["users"], dependencies=[Depends(current)])


def _admin_count(db: Session, exclude: str | None = None) -> int:
    q = (
        select(func.count(User.id))
        .join(Role)
        .where(Role.is_admin.is_(True), User.active.is_(True), User.via_alpha.is_(False))
    )
    if exclude:
        q = q.where(User.id != exclude)
    return db.scalar(q) or 0


def _role_out(role: Role, db: Session) -> dict:
    users = db.scalar(select(func.count(User.id)).where(User.role_id == role.id)) or 0
    return {
        "id": role.id,
        "name": role.name,
        "description": role.description,
        "is_admin": role.is_admin,
        "builtin": role.builtin,
        "chat_only": role.chat_only,
        "rules": role.rules or [],
        "limits": role.limits or {},
        "users": users,
    }


def _user_row(user: User) -> dict:
    return {
        **user_out(user),
        "active": user.active,
        "via_alpha": user.via_alpha,
        "limits": user.limits or {},
        "created_at": user.created_at,
        "last_login_at": user.last_login_at,
    }


def _check_role_grant(p: Principal, role: Role) -> None:
    if not p.covers(normalize_rules(role.rules or []), role.is_admin):
        raise HTTPException(403, "You cannot assign a role with permissions you do not have yourself")


# --- users ------------------------------------------------------------------------


@router.get("/users")
def list_users(p: Principal = Depends(current), db: Session = Depends(get_db)):
    ids = p.ids("users", "view")
    tokens = p.ids("user_tokens", "edit")  # people you may make API keys for are listed too
    users = db.scalars(select(User).order_by(User.username)).all()
    return [
        _user_row(u)
        for u in users
        if ids is None or tokens is None or u.id in ids or u.id in tokens or u.id == p.user_id
    ]


def _only_here(account: Account) -> bool:
    """Whether the account belongs to this building alone – only then may its admins change its login."""
    if account.is_alpha:
        return False
    here = buildings.current().id
    return all(m["building"].id == here for m in memberships(account.id, include_archived=True))


def _check_capacity(db: Session) -> None:
    cap = (buildings.current().limits or {}).get("max_users")
    if cap is not None:
        count = db.scalar(select(func.count(User.id)).where(User.active.is_(True), User.via_alpha.is_(False))) or 0
        if count >= cap:
            raise HTTPException(400, f"This building may have at most {int(cap)} users (set in the alpha area)")


@router.post("/users", status_code=201)
def create_user(body: UserIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """Adds a member: an existing account (by username – its password stays theirs) or a new account."""
    p.require("users", "edit")
    role = db.get(Role, body.role_id)
    if role is None:
        raise HTTPException(400, "Role not found")
    _check_role_grant(p, role)
    _check_capacity(db)
    account = account_by_username(body.username)
    if account is not None:
        existing = db.get(User, account.id)
        if existing is not None and existing.active and not existing.via_alpha:
            raise HTTPException(409, "This user is already a member of this building")
    else:
        if not body.password:
            raise HTTPException(400, "A temporary password is required")
        account = create_account(
            body.username,
            body.password,
            display_name=body.display_name or body.username,
            language=body.language,
            must_change=True,
        )
    user = add_member(account, role.id, limits=body.limits.model_dump(exclude_none=True))
    db.expire_all()
    user = db.get(User, user.id)
    user.via_alpha = False
    user.limits = body.limits.model_dump(exclude_none=True)
    user.active = body.active
    db.commit()
    return _user_row(user)


@router.put("/users/{user_id}")
def update_user(user_id: str, body: UserIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if user is None or not (p.can("users", "view", user_id) or user_id == p.user_id):
        raise HTTPException(404, "Not found")
    p.require("users", "edit", user_id)
    role = db.get(Role, body.role_id)
    if role is None:
        raise HTTPException(400, "Role not found")
    _check_role_grant(p, user.role)  # nobody edits an account more powerful than their own
    if role.id != user.role_id:
        if user_id == p.user_id and not p.is_admin:
            raise HTTPException(403, "You cannot change your own role")
        _check_role_grant(p, role)
    was_admin = user.role.is_admin and user.active
    if was_admin and (not role.is_admin or not body.active) and _admin_count(db, exclude=user.id) == 0:
        raise HTTPException(400, "This is the last active administrator")
    if user_id == p.user_id and not body.active:
        raise HTTPException(400, "You cannot deactivate yourself")
    account = get_account(user_id)
    username = body.username.strip().lower()
    login_changed = account is not None and (
        username != account.username
        or bool(body.password)
        or (body.display_name or body.username) != account.display_name
    )
    if login_changed and user_id != p.user_id and not (p.is_alpha or _only_here(account)):
        # The account is also used in other buildings: its name and password are its owner's (or alpha's).
        raise HTTPException(403, "This account is also used elsewhere – only its owner or the alpha admin changes it")
    if login_changed:
        with AlphaSession() as adb:
            row = adb.get(Account, user_id)
            if username != row.username and adb.scalar(select(Account).where(Account.username == username)):
                raise HTTPException(409, "This username is taken")
            row.username, row.display_name = username, body.display_name or body.username
            if body.password:
                row.password_hash = hash_password(body.password)
                row.must_change_password = user_id != p.user_id
                row.session_version += 1  # logs them out everywhere
            adb.commit()
            account = row
        mirror(account)
        db.expire_all()
        user = db.get(User, user_id)
    if user.active != body.active:
        user.session_version += 1
    user.role_id = role.id
    user.language = body.language
    user.limits = body.limits.model_dump(exclude_none=True)
    user.active = body.active
    db.commit()
    db.refresh(user)
    return _user_row(user)


@router.delete("/users/{user_id}", status_code=204)
def delete_user(user_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """Removes the membership in this building (the account itself stays, e.g. for other buildings)."""
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(404, "Not found")
    p.require("users", "edit", user_id)
    if user_id == p.user_id:
        raise HTTPException(400, "You cannot delete yourself")
    _check_role_grant(p, user.role)
    if user.role.is_admin and _admin_count(db, exclude=user.id) == 0:
        raise HTTPException(400, "This is the last active administrator")
    # Their conversations and runs stay (visible to room editors); their API tokens go with them.
    db.delete(user)
    db.commit()


# --- roles ------------------------------------------------------------------------


@router.get("/roles")
def list_roles(p: Principal = Depends(current), db: Session = Depends(get_db)):
    roles = db.scalars(select(Role).order_by(Role.is_admin.desc(), Role.name)).all()
    if p.can("users", "view") or p.can("roles", "view"):
        return [_role_out(r, db) for r in roles]
    ids = p.ids("roles", "view") or set()
    return [_role_out(r, db) for r in roles if r.id in ids]


@router.post("/roles", status_code=201)
def create_role(body: RoleIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    p.require("roles", "edit")
    rules = _rules(body)
    if not p.covers(rules):
        raise HTTPException(403, "A role cannot get permissions you do not have yourself")
    ensure_unique(db, Role.name, body.name, what="role")
    role = Role(
        name=body.name,
        description=body.description,
        rules=rules,
        limits=body.limits.model_dump(exclude_none=True),
        chat_only=body.chat_only,
    )
    db.add(role)
    db.commit()
    return _role_out(role, db)


@router.put("/roles/{role_id}")
def update_role(role_id: str, body: RoleIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    role = db.get(Role, role_id)
    if role is None:
        raise HTTPException(404, "Not found")
    p.require("roles", "edit", role_id)
    if role.builtin and role.id != USER_ROLE:
        raise HTTPException(400, "The administrator role cannot be changed")
    rules = _rules(body)
    if not p.covers(rules) or not p.covers(normalize_rules(role.rules or [])):
        raise HTTPException(403, "A role cannot get permissions you do not have yourself")
    ensure_unique(db, Role.name, body.name, exclude_id=role_id, what="role")
    role.name, role.description, role.rules = body.name, body.description, rules
    role.limits = body.limits.model_dump(exclude_none=True)
    # The built-in user role stays chat-only (its rooms can be picked).
    role.chat_only = True if role.id == USER_ROLE else body.chat_only
    db.commit()
    return _role_out(role, db)


@router.delete("/roles/{role_id}", status_code=204)
def delete_role(role_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    role = db.get(Role, role_id)
    if role is None:
        raise HTTPException(404, "Not found")
    p.require("roles", "edit", role_id)
    if role.builtin:
        raise HTTPException(400, "A built-in role cannot be deleted")
    if not p.covers(normalize_rules(role.rules or [])):
        raise HTTPException(403, "forbidden")
    if db.scalar(select(func.count(User.id)).where(User.role_id == role_id)):
        raise HTTPException(400, "Move its users to another role first")
    db.delete(role)
    db.commit()


def _rules(body: RoleIn) -> list[dict]:
    try:
        return normalize_rules([r.model_dump() for r in body.rules])
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


# --- API tokens -------------------------------------------------------------------


def _token_status(t: ApiToken) -> str:
    if t.revoked_at:
        return "revoked"
    expires = t.expires_at
    if expires is not None and (expires if expires.tzinfo else expires.replace(tzinfo=UTC)) <= datetime.now(UTC):
        return "expired"
    return "active"


def _token_out(t: ApiToken, names: dict[str, str] | None = None) -> dict:
    return {
        "id": t.id,
        "status": _token_status(t),
        "revoked_at": t.revoked_at,
        "revoked_by_name": (names or {}).get(t.revoked_by or "", ""),
        "name": t.name,
        "hint": t.hint,
        "created_at": t.created_at,
        "expires_at": t.expires_at,
        "last_used_at": t.last_used_at,
        "created_by": t.created_by,
        "created_by_name": (names or {}).get(t.created_by or "", ""),
    }


def _names(db: Session) -> dict[str, str]:
    return {u.id: u.display_name or u.username for u in db.scalars(select(User))}


def _issue(db: Session, user_id: str, body: TokenIn, created_by: str | None) -> dict:
    expires = body.expires_at
    if expires is not None:
        expires = expires.replace(tzinfo=UTC) if expires.tzinfo is None else expires
        if expires <= datetime.now(UTC):
            raise HTTPException(400, "The expiry date is in the past")
    token = new_api_token()
    row = ApiToken(
        user_id=user_id,
        name=body.name,
        token_hash=hash_api_token(token),
        hint=f"{token[:6]}…{token[-4:]}",
        expires_at=expires,
        created_by=created_by,
    )
    db.add(row)
    db.commit()
    # The only time the full token is returned.
    return {**_token_out(row, _names(db)), "token": token}


def _manage_tokens(db: Session, p: Principal, user_id: str) -> User:
    """Who may see, create and revoke someone's API keys: user editors, or the `user_tokens` right for them."""
    user = db.get(User, user_id)
    visible = p.can("users", "view", user_id) or p.can("user_tokens", "edit", user_id)
    if user is None or not visible:
        raise HTTPException(404, "Not found")
    if not (p.can("users", "edit", user_id) or p.can("user_tokens", "edit", user_id)):
        raise HTTPException(403, "forbidden")
    return user


@router.get("/me/tokens")
def my_tokens(p: Principal = Depends(current), db: Session = Depends(get_db)):
    rows = db.scalars(select(ApiToken).where(ApiToken.user_id == p.user_id).order_by(ApiToken.created_at))
    names = _names(db)
    return [_token_out(t, names) for t in rows]


@router.post("/me/tokens", status_code=201)
def create_token(body: TokenIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    return _issue(db, p.user_id, body, None)


@router.delete("/me/tokens/{token_id}", status_code=204)
def delete_my_token(token_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    row = db.get(ApiToken, token_id)
    if row is None or row.user_id != p.user_id:
        raise HTTPException(404, "Not found")
    db.delete(row)
    db.commit()


def _expire(db: Session, p: Principal, row: ApiToken) -> dict:
    if row.revoked_at is None:
        row.revoked_at = datetime.now(UTC)
        row.revoked_by = p.user_id
        db.commit()
    return _token_out(row, _names(db))


@router.post("/me/tokens/{token_id}/expire")
def expire_my_token(token_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """Stops the key now but keeps it in the list (unlike deleting it)."""
    row = db.get(ApiToken, token_id)
    if row is None or row.user_id != p.user_id:
        raise HTTPException(404, "Not found")
    return _expire(db, p, row)


@router.post("/users/{user_id}/tokens/{token_id}/expire")
def expire_token(user_id: str, token_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    _manage_tokens(db, p, user_id)
    row = db.get(ApiToken, token_id)
    if row is None or row.user_id != user_id:
        raise HTTPException(404, "Not found")
    return _expire(db, p, row)


@router.get("/users/{user_id}/tokens")
def user_tokens(user_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    _manage_tokens(db, p, user_id)
    rows = db.scalars(select(ApiToken).where(ApiToken.user_id == user_id).order_by(ApiToken.created_at))
    names = _names(db)
    return [_token_out(t, names) for t in rows]


@router.post("/users/{user_id}/tokens", status_code=201)
def create_user_token(user_id: str, body: TokenIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """An API key acting as another user. The key gets exactly that user's permissions, so it may only be
    made by administrators or by holders of `user_tokens` who already have all of that user's permissions."""
    if user_id == p.user_id:
        return _issue(db, p.user_id, body, None)
    if not (p.is_admin or p.can("user_tokens", "edit", user_id)):
        if p.can("users", "view", user_id):
            raise HTTPException(403, "You may not create API keys for this user")
        raise HTTPException(404, "Not found")
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(404, "Not found")
    if not user.active:
        raise HTTPException(400, "This account is deactivated")
    if not p.covers(normalize_rules(user.role.rules or []), user.role.is_admin):
        raise HTTPException(
            403,
            "This user has permissions you do not have yourself – "
            "only someone who has them may create API keys for them",
        )
    return _issue(db, user_id, body, p.user_id)


@router.delete("/users/{user_id}/tokens/{token_id}", status_code=204)
def revoke_token(user_id: str, token_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    _manage_tokens(db, p, user_id)
    row = db.get(ApiToken, token_id)
    if row is None or row.user_id != user_id:
        raise HTTPException(404, "Not found")
    db.delete(row)
    db.commit()
