"""MCP server configuration helpers: secrets, tool naming, schema clean-up."""

import hashlib
import json
import re
from typing import Any

from ..models import McpServer
from ..security import decrypt_secret, encrypt_secret

# Tool names must match ^[a-zA-Z0-9_-]{1,64}$ for Claude, OpenAI and Gemini alike.
_MAX_NAME = 64


def slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    return s[:24] or "server"


def tool_name(server_name: str, tool: str) -> str:
    """Name the model sees, e.g. mcp_github_create_issue."""
    name = re.sub(r"[^a-zA-Z0-9_-]", "_", f"mcp_{slug(server_name)}_{tool}")
    if len(name) > _MAX_NAME:
        digest = hashlib.sha1(name.encode()).hexdigest()[:6]
        name = f"{name[: _MAX_NAME - 7]}_{digest}"
    return name


def read_secrets(server: McpServer) -> dict[str, dict[str, str]]:
    if not server.secrets_enc:
        return {"env": {}, "headers": {}}
    data = json.loads(decrypt_secret(server.secrets_enc))
    return {"env": data.get("env") or {}, "headers": data.get("headers") or {}}


def write_secrets(server: McpServer, env: dict[str, str], headers: dict[str, str]) -> None:
    server.secrets_enc = encrypt_secret(json.dumps({"env": env, "headers": headers}))


def merge_secret_values(current: dict[str, str], incoming: dict[str, str | None]) -> dict[str, str]:
    """Incoming keys define the set; a None value keeps the stored value (the UI never sees it)."""
    out = {}
    for key, value in incoming.items():
        key = key.strip()
        if not key:
            continue
        if value is None:
            if key in current:
                out[key] = current[key]
        else:
            out[key] = value
    return out


def clean_schema(schema: dict[str, Any] | None) -> dict[str, Any]:
    """Input schema in a form every provider accepts."""
    schema = dict(schema or {})
    schema.pop("$schema", None)
    schema.setdefault("type", "object")
    schema.setdefault("properties", {})
    return schema


def config_signature(server: McpServer) -> str:
    """Changes whenever the connection must be re-established."""
    return hashlib.sha256(
        json.dumps([server.transport, server.command, server.args, server.url, server.secrets_enc]).encode()
    ).hexdigest()


def tool_settings(server: McpServer, tool: str) -> tuple[bool, bool]:
    """(enabled, requires approval) for one tool of the server."""
    override = (server.tool_overrides or {}).get(tool) or {}
    enabled = override.get("enabled", True)
    approval = override.get("require_approval")
    return bool(enabled), server.approval_default if approval is None else bool(approval)
