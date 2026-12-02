"""The alpha area: buildings, accounts, limits, overview. Only alpha administrators (session cookie)."""

import os
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Cookie, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from .. import buildings
from ..accounts import add_member, create_account, memberships, mirror
from ..alpha_db import Account, AlphaAudit, AlphaSession, BuildingRow
from ..alpha_db import record as alpha_record
from ..config import get_settings
from ..db import SessionLocal, reset_engine, run_migrations
from ..models import Room, RunUsage, UsageRecord, User
from ..security import hash_password
from .auth import account_out, building_out, session_account

router = APIRouter(prefix="/api/alpha", tags=["alpha"])

LIMIT_KEYS = ("max_users", "max_rooms", "monthly_cost_usd", "max_storage_mb")


def alpha(agent_studio_session: str | None = Cookie(default=None)) -> Account:
    account = session_account(agent_studio_session)
    if account is None:
        raise HTTPException(401, "not_authenticated")
    if not account.is_alpha:
        raise HTTPException(403, "Only alpha administrators may enter the alpha area")
    return account


class BuildingIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    slug: str = Field("", max_length=60)
    description: str = Field("", max_length=2000)
    trusted: bool = False
    status: str = "active"
    limits: dict[str, float | int | None] = Field(default_factory=dict)
    # Who administers it (an existing account); a new building may also create the account.
    admin_account_id: str | None = None


class AccountIn(BaseModel):
    username: str = Field(min_length=2, max_length=50, pattern=r"^[a-zA-Z0-9._-]+$")
    display_name: str = Field("", max_length=200)
    password: str | None = Field(None, min_length=6, max_length=200)
    language: str = "cs"
    is_alpha: bool = False
    active: bool = True


class MemberIn(BaseModel):
    account_id: str
    role_id: str = "admin"


def _limits(raw: dict[str, Any]) -> dict[str, Any]:
    out = {}
    for key in LIMIT_KEYS:
        value = raw.get(key)
        if value not in (None, ""):
            if float(value) < 0:
                raise HTTPException(400, f"{key} cannot be negative")
            out[key] = float(value) if key == "monthly_cost_usd" else int(value)
    return out


def _size_mb(*paths: Path) -> float:
    total = 0
    for root in paths:
        if not root.exists():
            continue
        for dirpath, _dirs, files in os.walk(root):
            if Path(dirpath) == get_settings().data_root:
                # The main building's folder holds the other buildings and all workspaces: not counted twice.
                _dirs[:] = [d for d in _dirs if d not in ("buildings", "workspaces")]
            for f in files:
                try:
                    total += os.path.getsize(os.path.join(dirpath, f))
                except OSError:
                    pass
    return round(total / 1_000_000, 1)


def _stats(b: buildings.Building) -> dict[str, Any]:
    month = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    with buildings.use(b):
        settings = get_settings()
        with SessionLocal() as db:
            users = db.scalar(select(func.count(User.id)).where(User.active.is_(True), User.via_alpha.is_(False)))
            rooms = db.scalar(select(func.count(Room.id)))
            cost = (db.scalar(select(func.sum(RunUsage.cost_usd)).where(RunUsage.created_at >= month)) or 0) + (
                db.scalar(select(func.sum(UsageRecord.cost_usd)).where(UsageRecord.created_at >= month)) or 0
            )
        storage = _size_mb(settings.data_dir, settings.workspaces_dir)
    return {"users": users or 0, "rooms": rooms or 0, "month_cost_usd": round(cost, 4), "storage_mb": storage}


def _row_out(row: BuildingRow, stats: bool = True) -> dict[str, Any]:
    b = buildings.by_id(row.id)
    out = {
        **building_out(b),
        "description": row.description,
        "limits": row.limits or {},
        "owner_account_id": row.owner_account_id,
        "created_at": row.created_at,
        "is_main": b.is_main,
    }
    if stats:
        out["stats"] = _stats(b)
    return out


@router.get("/overview")
def overview(account: Account = Depends(alpha)):
    with AlphaSession() as db:
        rows = db.scalars(select(BuildingRow).order_by(BuildingRow.position, BuildingRow.created_at)).all()
        accounts = db.scalar(select(func.count(Account.id))) or 0
    items = [_row_out(r) for r in rows]
    return {
        "buildings": items,
        "accounts": accounts,
        "totals": {
            "month_cost_usd": round(sum(i["stats"]["month_cost_usd"] for i in items), 4),
            "rooms": sum(i["stats"]["rooms"] for i in items),
        },
    }


@router.post("/buildings", status_code=201)
def create_building(body: BuildingIn, account: Account = Depends(alpha)):
    slug = buildings.slugify(body.slug or body.name)
    if not buildings.SLUG_RE.match(slug) or slug in ("alpha", "api", "assets"):
        raise HTTPException(400, "Use letters, digits and dashes for the address")
    with AlphaSession() as db:
        if db.scalar(select(BuildingRow).where(BuildingRow.slug == slug)):
            raise HTTPException(409, f"A building named '{slug}' already exists – choose another name")
        names = [b.name.strip().lower() for b in db.scalars(select(BuildingRow))]
        if body.name.strip().lower() in names:
            raise HTTPException(409, f"A building named '{body.name.strip()}' already exists – choose another name")
        admin = db.get(Account, body.admin_account_id) if body.admin_account_id else account
        if admin is None:
            raise HTTPException(400, "Account not found")
        row = BuildingRow(
            slug=slug,
            name=body.name.strip(),
            description=body.description,
            trusted=body.trusted,
            limits=_limits(body.limits),
            position=(db.scalar(select(func.max(BuildingRow.position))) or 0) + 1,
        )
        row.path = f"buildings/{row.id or ''}"
        db.add(row)
        db.flush()
        row.path = f"buildings/{row.id}"
        db.commit()
    buildings.refresh()
    b = buildings.by_id(row.id)
    with buildings.use(b):
        run_migrations()
        add_member(admin, "admin")
    alpha_record("building:create", account, row.id, row.name, admin=admin.username)
    with AlphaSession() as db:
        return _row_out(db.get(BuildingRow, row.id))


@router.put("/buildings/{building_id}")
def update_building(building_id: str, body: BuildingIn, account: Account = Depends(alpha)):
    with AlphaSession() as db:
        row = db.get(BuildingRow, building_id)
        if row is None:
            raise HTTPException(404, "Building not found")
        slug = buildings.slugify(body.slug or row.slug)
        if slug != row.slug:
            if row.path == "":
                raise HTTPException(400, "The address of the main building cannot change")
            if not buildings.SLUG_RE.match(slug) or db.scalar(select(BuildingRow).where(BuildingRow.slug == slug)):
                raise HTTPException(409, f"A building named '{slug}' already exists – choose another name")
        others = [b.name.strip().lower() for b in db.scalars(select(BuildingRow).where(BuildingRow.id != row.id))]
        if body.name.strip().lower() in others:
            raise HTTPException(409, f"A building named '{body.name.strip()}' already exists – choose another name")
        if body.status not in ("active", "archived"):
            raise HTTPException(400, "status must be active or archived")
        if row.path == "" and body.status != "active":
            raise HTTPException(400, "The main building cannot be archived")
        row.name, row.slug, row.description = body.name.strip(), slug, body.description
        row.trusted, row.status, row.limits = body.trusted, body.status, _limits(body.limits)
        db.commit()
    buildings.refresh()
    alpha_record("building:update", account, building_id, body.name, status=body.status, trusted=body.trusted)
    with AlphaSession() as db:
        return _row_out(db.get(BuildingRow, building_id))


@router.delete("/buildings/{building_id}", status_code=204)
def delete_building(building_id: str, confirm: str = "", account: Account = Depends(alpha)):
    """Deletes the building with all its data. `confirm` must repeat its address."""
    b = buildings.by_id(building_id)
    if b is None:
        raise HTTPException(404, "Building not found")
    if b.is_main:
        raise HTTPException(400, "The main building cannot be deleted")
    if confirm != b.slug:
        raise HTTPException(400, "Confirm with the building's address")
    from ..engine.runner import manager

    with buildings.use(b):
        settings = get_settings()
        if any(getattr(ctx, "building_id", None) == b.id for ctx in manager.active.values()):
            raise HTTPException(409, "Something is still running in the building")
        reset_engine(settings.database_url)
        data, workspaces = settings.data_dir, settings.workspaces_dir
    root = get_settings().data_root.resolve()
    for path in (data, workspaces):
        if root in path.resolve().parents:  # never outside the data root
            shutil.rmtree(path, ignore_errors=True)
    with AlphaSession() as db:
        row = db.get(BuildingRow, building_id)
        db.delete(row)
        db.commit()
    buildings.refresh()
    alpha_record("building:delete", account, building_id, b.name)


@router.get("/buildings/{building_id}/members")
def members(building_id: str, account: Account = Depends(alpha)):
    b = buildings.by_id(building_id)
    if b is None:
        raise HTTPException(404, "Building not found")
    with buildings.use(b), SessionLocal() as db:
        rows = db.scalars(select(User).order_by(User.username)).all()
        return [
            {
                "id": u.id,
                "username": u.username,
                "display_name": u.display_name,
                "role": u.role.name if u.role else "",
                "role_id": u.role_id,
                "is_admin": bool(u.role and u.role.is_admin),
                "active": u.active,
                "via_alpha": u.via_alpha,
            }
            for u in rows
        ]


@router.post("/buildings/{building_id}/members", status_code=201)
def add_building_member(building_id: str, body: MemberIn, account: Account = Depends(alpha)):
    """Makes an account a member (by default the administrator) of the building."""
    b = buildings.by_id(building_id)
    with AlphaSession() as db:
        target = db.get(Account, body.account_id)
    if b is None or target is None:
        raise HTTPException(404, "Not found")
    with buildings.use(b), SessionLocal() as db:
        from ..models import Role

        if db.get(Role, body.role_id) is None:
            raise HTTPException(400, "Role not found in this building")
        add_member(target, body.role_id)
    alpha_record("building:member", account, b.id, target.username, role=body.role_id)
    return members(building_id, account)


@router.get("/accounts")
def list_accounts(account: Account = Depends(alpha)):
    with AlphaSession() as db:
        rows = db.scalars(select(Account).order_by(Account.username)).all()
    return [
        {
            "id": a.id,
            "username": a.username,
            "display_name": a.display_name,
            "active": a.active,
            "is_alpha": a.is_alpha,
            "must_change_password": a.must_change_password,
            "created_at": a.created_at,
            "last_login_at": a.last_login_at,
            "buildings": [
                {"id": m["building"].id, "name": m["building"].name, "role": m["role"], "via_alpha": m["via_alpha"]}
                for m in memberships(a.id, include_archived=True)
            ],
        }
        for a in rows
    ]


@router.post("/accounts", status_code=201)
def create_alpha_account(body: AccountIn, account: Account = Depends(alpha)):
    if not body.password:
        raise HTTPException(400, "A temporary password is required")
    new = create_account(
        body.username,
        body.password,
        display_name=body.display_name,
        language=body.language,
        is_alpha=body.is_alpha,
        must_change=True,
    )
    alpha_record("account:create", account, None, new.username, is_alpha=body.is_alpha)
    return {"id": new.id, "username": new.username}


@router.put("/accounts/{account_id}")
def update_alpha_account(account_id: str, body: AccountIn, account: Account = Depends(alpha)):
    with AlphaSession() as db:
        row = db.get(Account, account_id)
        if row is None:
            raise HTTPException(404, "Not found")
        name = body.username.strip().lower()
        if name != row.username and db.scalar(select(Account).where(Account.username == name)):
            raise HTTPException(409, "This username is taken")
        alphas = db.scalar(select(func.count(Account.id)).where(Account.is_alpha.is_(True), Account.active.is_(True)))
        if row.is_alpha and row.active and (not body.is_alpha or not body.active) and alphas <= 1:
            raise HTTPException(400, "This is the last alpha administrator")
        if row.id == account.id and not body.active:
            raise HTTPException(400, "You cannot deactivate yourself")
        changed_access = row.active != body.active or bool(body.password)
        row.username, row.display_name, row.language = name, body.display_name or name, body.language
        row.is_alpha, row.active = body.is_alpha, body.active
        if body.password:
            row.password_hash = hash_password(body.password)
            row.must_change_password = row.id != account.id
        if changed_access:
            row.session_version += 1
        db.commit()
    mirror(row)
    alpha_record("account:update", account, None, row.username, is_alpha=row.is_alpha, active=row.active)
    return account_out(row)


@router.get("/audit")
def alpha_audit(limit: int = 200, account: Account = Depends(alpha)):
    with AlphaSession() as db:
        rows = db.scalars(select(AlphaAudit).order_by(AlphaAudit.id.desc()).limit(min(limit, 1000))).all()
    names = {b.id: b.name for b in buildings.all_buildings()}
    return [
        {
            "id": r.id,
            "at": r.at,
            "username": r.username,
            "action": r.action,
            "building_id": r.building_id,
            "building": names.get(r.building_id or "", ""),
            "target": r.target,
            "details": r.details,
        }
        for r in rows
    ]
