"""Approval rules of a room: "always approve tool X (of agent Y)" – kept in `room.config.approval_rules`.

Rules are changed only through their own endpoints (room edit); a room PUT keeps them as they are.
"""

from typing import Any


def rules(config: dict | None) -> list[dict[str, Any]]:
    value = (config or {}).get("approval_rules")
    return [r for r in value if isinstance(r, dict) and r.get("tool")] if isinstance(value, list) else []


def rule_for(config: dict | None, agent_id: str, tool: str) -> dict[str, Any] | None:
    """The rule that approves this call without asking, if any (all agents or just this one)."""
    for rule in rules(config):
        if rule["tool"] == tool and rule.get("agent_id") in (None, agent_id):
            return rule
    return None
