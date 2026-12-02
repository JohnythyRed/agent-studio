"""Practice buildings (training.py): your own access and entry, the practice building itself (view as a role,
progress of the guide), and the alpha administrator's control over everyone's access."""

import asyncio
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Cookie, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from .. import buildings, training
from ..access import Principal
from ..alpha_db import Account
from ..db import SessionLocal
from ..models import KBDocument, Message, Role, RunEvent, Task, User
from .alpha import alpha
from .auth import current, session_account

router = APIRouter(tags=["training"])


def _account(agent_studio_session: str | None = Cookie(default=None)) -> Account:
    account = session_account(agent_studio_session)
    if account is None:
        raise HTTPException(401, "not_authenticated")
    return account


def _fail(exc: training.TrainingError):
    raise HTTPException(403, str(exc)) from exc


@router.get("/api/training/me")
def my_training(account: Account = Depends(_account)):
    return training.status(account.id)


@router.post("/api/training/enter")
async def enter_training(account: Account = Depends(_account)):
    try:
        b = await asyncio.to_thread(training.enter, account)
    except training.TrainingError as exc:
        _fail(exc)
    training.queue_documents(b)
    return {"slug": b.slug, "prefix": b.prefix, "status": training.status(account.id)}


@router.post("/api/training/reset")
async def reset_training(account: Account = Depends(_account)):
    """Starts the practice building over with fresh sample data."""
    try:
        b = await asyncio.to_thread(training.reset, account)
    except training.TrainingError as exc:
        _fail(exc)
    training.queue_documents(b)
    return {"slug": b.slug, "prefix": b.prefix}


# --- inside the practice building ------------------------------------------------------------------------------

STEPS = ("message", "approval", "task", "template", "knowledge", "pin", "view_as")


def _progress(user_id: str) -> dict[str, bool]:
    with SessionLocal() as db:
        user = db.get(User, user_id)
        ui = (user.ui_prefs or {}) if user else {}
        return {
            "message": bool(db.scalar(select(func.count(Message.id)).where(Message.role == "user"))),
            "approval": bool(db.scalar(select(func.count(RunEvent.id)).where(RunEvent.type == "approval_resolved"))),
            "task": bool(db.scalar(select(func.count(Task.id)).where(Task.status.in_(("review", "done"))))),
            "template": any((t.source_ref or {}).get("template") for t in db.scalars(select(Task))),
            "knowledge": bool(
                db.scalar(
                    select(func.count(RunEvent.id)).where(
                        RunEvent.type == "tool_call", func.json_extract(RunEvent.data, "$.tool").like("kb_%")
                    )
                )
            )
            or bool(db.scalar(select(func.count(KBDocument.id)).where(KBDocument.sha256 != "seed"))),
            "pin": bool(ui.get("pinned_rooms")),
            "view_as": bool(ui.get("training_viewed_as")),
        }


@router.get("/api/training/here")
def here(p: Principal = Depends(current)):
    b = buildings.current()
    if b.kind != "training":
        return {"training": False}
    with SessionLocal() as db:
        user = db.get(User, p.user_id)
        roles = [{"id": r.id, "name": r.name} for r in db.scalars(select(Role).where(Role.id.in_(training.VIEW_AS)))]
        role = user.role_id if user else None
    roles.sort(key=lambda r: training.VIEW_AS.index(r["id"]))
    progress = _progress(p.user_id)
    return {
        "training": True,
        "owner": b.owner_account_id == p.user_id,
        "expires_at": b.expires_at,
        "role_id": role,
        "roles": roles,
        "steps": [{"id": s, "done": progress[s]} for s in STEPS],
    }


class ViewAsIn(BaseModel):
    role_id: str


@router.post("/api/training/view-as")
def view_as(body: ViewAsIn, p: Principal = Depends(current)):
    """Look at the app as another (safe) role – only the owner, only in their practice building."""
    try:
        training.view_as(p.user_id, body.role_id)
    except training.TrainingError as exc:
        _fail(exc)
    with SessionLocal() as db:
        user = db.get(User, p.user_id)
        user.ui_prefs = {**(user.ui_prefs or {}), "training_viewed_as": True}
        db.commit()
    return here(p)


# --- alpha -----------------------------------------------------------------------------------------------------


class SettingsIn(BaseModel):
    enabled: bool = True
    days: int = Field(training.DEFAULT_DAYS, ge=1, le=365)


class AccessIn(BaseModel):
    action: Literal["grant", "revoke", "set", "days"]
    days: int | None = Field(None, ge=1, le=365)
    expires_at: datetime | None = None


@router.get("/api/alpha/training")
def alpha_overview(account: Account = Depends(alpha)):
    return {"settings": training.settings(), "items": training.overview()}


@router.put("/api/alpha/training/settings")
def alpha_settings(body: SettingsIn, account: Account = Depends(alpha)):
    try:
        out = training.set_settings(body.enabled, body.days)
    except training.TrainingError as exc:
        raise HTTPException(400, str(exc)) from exc
    return out


@router.put("/api/alpha/training/{account_id}")
def alpha_access(account_id: str, body: AccessIn, account: Account = Depends(alpha)):
    try:
        training.manage(account_id, body.action, account, days=body.days, expires_at=body.expires_at)
    except training.TrainingError as exc:
        raise HTTPException(400, str(exc)) from exc
    return training.status(account_id)
