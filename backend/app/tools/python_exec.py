"""Run agents' code: in the sandbox container when configured (Docker), else in a local subprocess."""

import asyncio
import os
import sys
from typing import Any

from .. import buildings, sandbox
from ..config import get_settings
from ..plugins import register_tool
from .base import Tool, ToolContext, ToolError, truncate


@register_tool
class RunPython(Tool):
    name = "run_python"
    description = (
        "Execute a Python script in the shared workspace and return stdout/stderr. "
        "Files written to the current directory stay in the workspace."
    )
    label = {"cs": "Spuštění Pythonu", "en": "Run Python"}
    requires_approval_default = True
    parameters = {
        "type": "object",
        "properties": {"code": {"type": "string"}},
        "required": ["code"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        timeout = get_settings().python_timeout
        if sandbox.configured():
            return await _in_sandbox(ctx, "python", args["code"], timeout, False)
        if not buildings.current().trusted:
            # Without the sandbox the code would run on the server itself: only trusted buildings allow it.
            raise ToolError("Code runs only in the sandbox in this building – ask the administrator to set it up")
        # Minimal environment: the app's API keys and secrets are not inherited.
        env = {"PATH": os.environ.get("PATH", ""), "HOME": str(ctx.workspace), "PYTHONIOENCODING": "utf-8"}
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            "-c",
            args["code"],
            cwd=ctx.workspace,
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout)
        except TimeoutError:
            proc.kill()
            await proc.wait()
            return f"Timed out after {timeout} s"
        parts = [f"exit code: {proc.returncode}"]
        if out:
            parts.append("stdout:\n" + out.decode(errors="replace"))
        if err:
            parts.append("stderr:\n" + err.decode(errors="replace"))
        return truncate("\n".join(parts))


async def _in_sandbox(ctx: ToolContext, language: str, code: str, timeout: int, network: bool) -> str:
    try:
        result = await sandbox.execute(ctx.workspace, language, code, timeout, network)
    except sandbox.SandboxError as exc:
        raise ToolError(str(exc)) from exc
    return truncate(sandbox.format_result(result))


@register_tool
class RunCode(Tool):
    name = "run_code"
    description = (
        "Run a Python, Bash or Node.js script in an isolated sandbox with the room workspace as the current "
        "directory (files written there stay). No internet unless network is true and the room allows it. "
        "Python has numpy, pandas, matplotlib, openpyxl, pillow, python-docx, httpx and beautifulsoup4."
    )
    label = {"cs": "Spuštění kódu v sandboxu", "en": "Run code in sandbox"}
    requires_approval_default = True
    parameters = {
        "type": "object",
        "properties": {
            "language": {"type": "string", "enum": ["python", "bash", "node"]},
            "code": {"type": "string"},
            "timeout": {"type": "integer", "minimum": 1, "maximum": 300, "description": "Seconds, default 60"},
            "network": {"type": "boolean", "description": "Needs internet access (only if the room allows it)"},
        },
        "required": ["language", "code"],
    }
    allow_network = False

    def bind(self, db, room) -> "Tool | None":
        bound = RunCode()
        bound.allow_network = bool(((room.config or {}).get("sandbox") or {}).get("network")) if room else False
        if not bound.allow_network:
            props = {k: v for k, v in self.parameters["properties"].items() if k != "network"}
            bound.parameters = {**self.parameters, "properties": props}
            bound.description = self.description.replace(
                "No internet unless network is true and the room allows it.", "No internet access."
            )
        return bound

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        if not sandbox.configured():
            raise ToolError("The code sandbox is not set up – start the app with docker compose (see README)")
        network = bool(args.get("network")) and self.allow_network
        timeout = int(args.get("timeout") or get_settings().python_timeout)
        return await _in_sandbox(ctx, str(args.get("language") or "python"), str(args["code"]), timeout, network)
