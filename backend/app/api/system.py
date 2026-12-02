"""Settings, usage statistics and the catalogue of providers/tools/strategies."""

import re
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import sandbox
from ..access import Principal
from ..db import get_db
from ..engine.runner import month_usage
from ..models import Room, Run, RunUsage, User
from ..plugins import EMBEDDERS, PROVIDERS, STRATEGIES, TOOLS
from ..pricing import DEFAULT_PRICING
from ..settings_store import PUBLIC_KEYS, get_setting, set_setting
from ..team import default_model
from .auth import current, require_auth
from .schemas import RunOut, SettingsUpdate

router = APIRouter(prefix="/api", tags=["system"], dependencies=[Depends(require_auth)])

LIMIT_KEYS = {"max_cost_usd_per_run", "max_tokens_per_run", "monthly_cost_usd", "monthly_tokens"}


@router.get("/meta")
def meta(db: Session = Depends(get_db)):
    provider, model = default_model(db)
    return {
        # Used for new agents: the best provider you have a key for, otherwise the demo.
        "default_model": {"provider": provider, "model": model},
        "providers": [p.describe() for p in PROVIDERS.values()],
        "embedders": [e.describe() for e in EMBEDDERS.values()],
        "tools": [t.describe() for t in TOOLS.values()],
        "strategies": [s.describe() for s in STRATEGIES.values()],
    }


@router.get("/sandbox")
async def sandbox_status(p: Principal = Depends(current)):
    """Whether the code sandbox containers are reachable (shown in Settings and the room editor)."""
    return await sandbox.status()


@router.get("/settings")
def read_settings(db: Session = Depends(get_db)):
    return {key: get_setting(db, key) for key in PUBLIC_KEYS} | {"default_pricing": DEFAULT_PRICING}


@router.put("/settings")
def write_settings(body: SettingsUpdate, p: Principal = Depends(current), db: Session = Depends(get_db)):
    p.require("settings", "edit")
    if body.language is not None:
        if body.language not in ("cs", "en"):
            raise HTTPException(400, "Unsupported language")
        set_setting(db, "language", body.language)
    if body.approvals_enabled is not None:
        set_setting(db, "approvals_enabled", body.approvals_enabled)
    if body.limits is not None:
        limits = {}
        for key in LIMIT_KEYS:
            value = body.limits.get(key)
            if value is not None and (not isinstance(value, int | float) or value < 0):
                raise HTTPException(400, f"Invalid value for {key}")
            limits[key] = value
        set_setting(db, "limits", limits)
    if body.pricing is not None:
        set_setting(db, "pricing", body.pricing)
    if body.public_base_url is not None:
        url = body.public_base_url.strip().rstrip("/")
        if url and not re.fullmatch(r"https?://[^\s/]+(/[^\s]*)?", url):
            raise HTTPException(400, "The public address is a URL like https://agents.example.com")
        set_setting(db, "public_base_url", url)
    if body.audit_retention_days is not None:
        set_setting(db, "audit_retention_days", body.audit_retention_days)
    return read_settings(db)


def usage_breakdown(db: Session, condition, by_user: bool = False) -> dict:
    """Spending of model calls grouped by agent, by model and by routing role."""
    sums = (
        func.count(RunUsage.id),
        func.coalesce(func.sum(RunUsage.input_tokens + RunUsage.output_tokens), 0),
        func.coalesce(func.sum(RunUsage.cost_usd), 0.0),
    )

    def rows(*cols):
        query = select(*cols, *sums).where(condition).group_by(*cols).order_by(func.sum(RunUsage.cost_usd).desc())
        return db.execute(query).all()

    def nums(r, n):
        return {"calls": r[n], "tokens": int(r[n + 1]), "cost_usd": float(r[n + 2])}

    rooms = dict(db.execute(select(Room.id, Room.name)).all())
    return {
        "by_agent": [
            {"agent_id": r[0], "agent_name": r[1], "room_id": r[2], "room_name": rooms.get(r[2], ""), **nums(r, 3)}
            for r in rows(RunUsage.agent_id, RunUsage.agent_name, RunUsage.room_id)
        ],
        "by_model": [{"provider": r[0], "model": r[1], **nums(r, 2)} for r in rows(RunUsage.provider, RunUsage.model)],
        "by_role": [{"role": r[0], **nums(r, 1)} for r in rows(RunUsage.role)],
        **({"by_user": _by_user(db, rows(RunUsage.user_id), nums)} if by_user else {}),
    }


def _by_user(db: Session, rows, nums) -> list[dict]:
    names = {u.id: u.display_name or u.username for u in db.scalars(select(User))}
    return [{"user_id": r[0], "name": names.get(r[0], "—"), **nums(r, 1)} for r in rows]


@router.get("/usage")
def usage(p: Principal = Depends(current), db: Session = Depends(get_db)):
    """The whole app's spending (with the usage permission), otherwise only your own."""
    everything = p.can("usage", "view")
    mine = None if everything else p.user_id
    month_cost, month_tokens = month_usage(db, mine)
    my_cost, my_tokens = month_usage(db, p.user_id)
    user = db.get(User, p.user_id)
    my_limits = {**(user.role.limits or {}), **(user.limits or {})} if user else {}
    start = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    run_scope = [Run.user_id == mine] if mine else []
    per_room = db.execute(
        select(
            Room.id,
            Room.name,
            func.count(Run.id),
            func.coalesce(func.sum(Run.cost_usd), 0.0),
            func.coalesce(func.sum(Run.input_tokens + Run.output_tokens), 0),
        )
        .join(Run, Run.room_id == Room.id)
        .where(Run.started_at >= start, *run_scope)
        .group_by(Room.id)
        .order_by(func.sum(Run.cost_usd).desc())
    ).all()
    recent = db.scalars(select(Run).where(*run_scope).order_by(Run.started_at.desc()).limit(20)).all()
    usage_scope = RunUsage.created_at >= start
    if mine:
        usage_scope = usage_scope & (RunUsage.user_id == mine)
    breakdown = usage_breakdown(db, usage_scope, by_user=everything)
    return {
        **breakdown,
        "scope": "all" if everything else "mine",
        "month": {"cost_usd": month_cost, "tokens": month_tokens},
        "me": {"cost_usd": my_cost, "tokens": my_tokens, "limits": my_limits},
        "limits": get_setting(db, "limits"),
        "rooms": [
            {"room_id": r[0], "name": r[1], "runs": r[2], "cost_usd": float(r[3]), "tokens": int(r[4])}
            for r in per_room
        ],
        "recent_runs": [RunOut.model_validate(r) for r in recent],
    }
