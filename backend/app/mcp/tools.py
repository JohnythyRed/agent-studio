"""Agent-facing tools backed by MCP servers."""

from typing import Any

from sqlalchemy.orm import Session

from ..models import Agent, McpServer
from ..tools.base import Tool, ToolContext, ToolError
from .client import McpError, ServerSpec, mcp_manager
from .config import clean_schema, tool_name, tool_settings


class McpTool(Tool):
    """One tool of one MCP server. Built per run from the server's cached tool list."""

    def __init__(self, spec: ServerSpec, tool: dict[str, Any], requires_approval: bool, approval_if: str = "") -> None:
        self.spec = spec
        # Regex over the call's arguments: a match always needs a person, even where approvals are switched off
        # (e.g. the browser's click on "Objednat" / "Zaplatit" / a login button).
        self.approval_if = approval_if
        self.remote_name = tool["name"]
        self.name = tool_name(spec.name, tool["name"])
        title = tool.get("title") or tool["name"]
        self.description = f"[MCP: {spec.name}] {tool.get('description') or title}"
        self.parameters = clean_schema(tool.get("input_schema"))
        self.requires_approval_default = requires_approval
        self.label = {"cs": f"{spec.name}: {title}", "en": f"{spec.name}: {title}"}

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        try:
            text, is_error = await mcp_manager.call_tool(self.spec, self.remote_name, args)
        except McpError as exc:
            raise ToolError(str(exc)) from exc
        if is_error:
            raise ToolError(text)
        return text


def agent_mcp_tools(db: Session, agent: Agent) -> list[tuple[Tool, bool]]:
    """(tool, requires approval) for every MCP tool the agent may use."""
    out: list[tuple[Tool, bool]] = []
    for entry in agent.mcp or []:
        server = db.get(McpServer, entry.get("server_id"))
        if server is None or not server.enabled:
            continue
        spec = ServerSpec.from_row(server)
        allowed = entry.get("tools")  # None = every tool, also ones added later
        for tool in server.tools_cache or []:
            enabled, approval = tool_settings(server, tool["name"])
            if not enabled or (allowed is not None and tool["name"] not in allowed):
                continue
            rule = ((server.tool_overrides or {}).get(tool["name"]) or {}).get("approval_if") or ""
            out.append((McpTool(spec, tool, approval, rule), approval))
    return out
