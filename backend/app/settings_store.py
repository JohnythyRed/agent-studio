"""App-wide settings stored in the app_settings table, with defaults."""

import copy
from typing import Any

from sqlalchemy.orm import Session

from .models import AppSetting

DEFAULTS: dict[str, Any] = {
    "language": "cs",
    # Master switch: when off, no tool call asks for approval.
    "approvals_enabled": True,
    "limits": {
        # Per run (a room may set its own values).
        "max_cost_usd_per_run": 2.0,
        "max_tokens_per_run": 1_000_000,
        # Calendar month totals across all runs; null = unlimited.
        "monthly_cost_usd": 50.0,
        "monthly_tokens": None,
    },
    # Price overrides in USD per 1M tokens: {"model-prefix": {"input": 1, "output": 2}}
    "pricing": {},
    # How long the activity log keeps entries.
    "audit_retention_days": 365,
    # How the internet reaches this app (a tunnel, e.g. https://agents.example.com) – for chat webhooks.
    "public_base_url": "",
}

PUBLIC_KEYS = ("language", "approvals_enabled", "limits", "pricing", "audit_retention_days", "public_base_url")


def get_setting(db: Session, key: str) -> Any:
    row = db.get(AppSetting, key)
    if row is not None:
        value = row.value
        default = DEFAULTS.get(key)
        if isinstance(default, dict) and isinstance(value, dict):
            return {**default, **value}
        return value
    return copy.deepcopy(DEFAULTS.get(key))


def set_setting(db: Session, key: str, value: Any) -> None:
    row = db.get(AppSetting, key)
    if row is None:
        db.add(AppSetting(key=key, value=value))
    else:
        row.value = value
    db.commit()


def effective_limits(db: Session) -> dict[str, Any]:
    """The building's limits, capped by what the alpha administrator allows the building (monthly cost)."""
    from .buildings import current

    limits = get_setting(db, "limits")
    cap = (current().limits or {}).get("monthly_cost_usd")
    if cap is not None:
        own = limits.get("monthly_cost_usd")
        limits["monthly_cost_usd"] = cap if own is None else min(own, cap)
    return limits
