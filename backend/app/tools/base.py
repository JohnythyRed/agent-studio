"""Tool interface.

A tool is a function an agent may call. Subclass `Tool`, decorate it with
`@register_tool` and it shows up in the agent editor.
"""

from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..providers.base import Usage


@dataclass
class ToolContext:
    workspace: Path  # per-room sandbox directory
    run_id: str
    agent_id: str
    agent_name: str
    span: str = ""  # id of the agent invocation making the call
    call_id: str = ""  # id of this tool call
    room_id: str = ""
    user_id: str | None = None  # whom the run acts as
    # Adds spending made by the tool itself (e.g. query embeddings) to the run budget; returns the cost.
    record_usage: Callable[[str, Usage], float] | None = None
    # Asks the user a question and waits for the answer: (question, options) -> answer.
    ask: Callable[[str, list[str]], Awaitable[str]] | None = None


class ToolError(Exception):
    """Error returned to the model as a failed tool result."""


class Tool(ABC):
    name: str
    description: str
    parameters: dict[str, Any] = {"type": "object", "properties": {}}
    # Whether calling it needs your approval unless you switch it off per agent.
    requires_approval_default: bool = False
    # i18n labels for the UI.
    label: dict[str, str] = {}

    @abstractmethod
    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str: ...

    def bind(self, db, room) -> "Tool | None":
        """Specialise the tool for one room when a run starts (None = not usable there)."""
        return self

    def describe(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters,
            "requires_approval_default": self.requires_approval_default,
            "label": self.label or {"cs": self.name, "en": self.name},
        }


def safe_path(workspace: Path, rel: str) -> Path:
    """Resolve `rel` inside the workspace, refusing anything that escapes it."""
    root = workspace.resolve()
    target = (root / (rel or ".")).resolve()
    if target != root and root not in target.parents:
        raise ToolError(f"Path '{rel}' is outside the workspace")
    return target


def truncate(text: str, limit: int = 20000) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n\n[… truncated, {len(text) - limit} more characters]"
