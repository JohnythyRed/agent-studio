"""Example plugin - copy this file to e.g. plugins/my_tools.py and restart the app.

Files in plugins/ whose name does not start with "_" are loaded at startup.
A plugin can register tools, model providers and orchestration strategies.
"""

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.plugins import register_tool
from app.tools.base import Tool, ToolContext, ToolError


@register_tool
class CurrentTime(Tool):
    name = "current_time"
    description = "Current date and time in a given IANA time zone (default Europe/Prague)."
    label = {"cs": "Aktuální čas", "en": "Current time"}
    parameters = {
        "type": "object",
        "properties": {"timezone": {"type": "string", "description": "e.g. Europe/Prague"}},
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        try:
            tz = ZoneInfo(args.get("timezone") or "Europe/Prague")
        except Exception as exc:
            raise ToolError(f"Unknown time zone: {args.get('timezone')}") from exc
        return datetime.now(tz).isoformat(timespec="seconds")
