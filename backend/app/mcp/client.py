"""Long-lived connections to MCP servers.

Each server gets one background task that keeps the session open (for stdio servers: the
subprocess stays running), so tool calls are fast. Connections start lazily on first use,
reconnect after a crash and restart when the server's configuration changes.
"""

import asyncio
import json
import logging
import os
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mcp import StdioServerParameters, types
from mcp.client.client import Client
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

from .. import buildings
from ..config import get_settings
from ..models import McpServer
from .config import config_signature, read_secrets

log = logging.getLogger(__name__)

# Passed through to stdio servers on top of the SDK's minimal environment (never API keys).
PASS_THROUGH_ENV = (
    "NPM_CONFIG_CACHE",
    "UV_CACHE_DIR",
    "UV_TOOL_DIR",
    "NODE_EXTRA_CA_CERTS",
    "SSL_CERT_FILE",
    "HTTPS_PROXY",
    "HTTP_PROXY",
    "NO_PROXY",
)
CONNECT_TIMEOUT = 90  # first `npx`/`uvx` run downloads the package
MAX_RESULT_CHARS = 30_000


class McpError(Exception):
    pass


@dataclass
class ServerSpec:
    """Everything needed to connect, copied out of the DB row."""

    id: str
    name: str
    transport: str
    command: str
    args: list[str]
    url: str
    env: dict[str, str]
    headers: dict[str, str]
    timeout_s: int
    signature: str

    @classmethod
    def from_row(cls, server: McpServer) -> "ServerSpec":
        secrets = read_secrets(server)
        return cls(
            id=server.id,
            name=server.name,
            transport=server.transport,
            command=server.command,
            args=list(server.args or []),
            url=server.url,
            env=secrets["env"],
            headers=secrets["headers"],
            timeout_s=server.timeout_s or 120,
            signature=config_signature(server),
        )


def log_path(server_id: str) -> Path:
    folder = get_settings().data_dir / "mcp" / server_id
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "stderr.log"


def tail_log(server_id: str, lines: int = 80) -> str:
    path = log_path(server_id)
    if not path.exists():
        return ""
    return "\n".join(path.read_text(errors="replace").splitlines()[-lines:])


class Connection:
    def __init__(self, spec: ServerSpec) -> None:
        self.spec = spec
        self.client: Client | None = None
        self.error: BaseException | None = None
        self._ready = asyncio.Event()
        self._stop = asyncio.Event()
        self._task: asyncio.Task | None = None

    @property
    def alive(self) -> bool:
        return self.client is not None and self._task is not None and not self._task.done()

    def _transport(self, errlog):
        s = self.spec
        if s.transport == "stdio":
            if not s.command:
                raise McpError("No command configured")
            if not buildings.current().trusted:
                raise McpError("Command (stdio) servers run only in trusted buildings")
            cwd = log_path(s.id).parent
            env = {k: os.environ[k] for k in PASS_THROUGH_ENV if k in os.environ} | s.env
            return stdio_client(
                StdioServerParameters(command=s.command, args=s.args, env=env or None, cwd=str(cwd)),
                errlog=errlog,
            )
        if s.transport == "http":
            if not s.url:
                raise McpError("No URL configured")
            return streamable_http_client(s.url, http_client=create_mcp_http_client(headers=s.headers or None))
        raise McpError(f"Unknown transport '{s.transport}'")

    async def _run(self) -> None:
        errlog = open(log_path(self.spec.id), "a", buffering=1)  # noqa: SIM115 - lives as long as the task
        try:
            async with Client(self._transport(errlog), read_timeout_seconds=self.spec.timeout_s) as client:
                self.client = client
                self._ready.set()
                await self._stop.wait()
        except BaseException as exc:  # noqa: BLE001 - reported to the caller, task must not die loudly
            self.error = exc
            if not isinstance(exc, asyncio.CancelledError):
                log.warning("MCP server %s disconnected: %s", self.spec.name, _describe(exc))
        finally:
            self.client = None
            self._ready.set()
            errlog.close()

    async def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name=f"mcp:{self.spec.name}")
        try:
            await asyncio.wait_for(self._ready.wait(), CONNECT_TIMEOUT)
        except TimeoutError as exc:
            await self.close()
            raise McpError(f"'{self.spec.name}' did not start within {CONNECT_TIMEOUT} s") from exc
        if self.client is None:
            raise McpError(f"Cannot connect to '{self.spec.name}': {_describe(self.error)}")

    async def close(self) -> None:
        self._stop.set()
        if self._task is not None:
            try:
                await asyncio.wait_for(asyncio.shield(self._task), 10)
            except (TimeoutError, Exception):
                self._task.cancel()
                with suppress(BaseException):
                    await self._task


def _describe(exc: BaseException | None) -> str:
    if exc is None:
        return "unknown error"
    # anyio wraps failures in exception groups; show the innermost useful message.
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        exc = exc.exceptions[0]
    if isinstance(exc, FileNotFoundError):
        return f"command not found ({exc.filename or exc})"
    return f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__


def format_result(result: types.CallToolResult) -> tuple[str, bool]:
    parts: list[str] = []
    for item in result.content or []:
        if isinstance(item, types.TextContent):
            parts.append(item.text)
        elif isinstance(item, types.ImageContent):
            parts.append(f"[image {item.mime_type}, {len(item.data) * 3 // 4} bytes]")
        elif isinstance(item, types.AudioContent):
            parts.append(f"[audio {item.mime_type}]")
        elif isinstance(item, types.EmbeddedResource):
            res = item.resource
            text = getattr(res, "text", None)
            parts.append(f"[resource {res.uri}]\n{text}" if text else f"[resource {res.uri}]")
        elif isinstance(item, types.ResourceLink):
            parts.append(f"[link {item.uri}] {item.name or ''}".strip())
    if not parts and result.structured_content is not None:
        parts.append(json.dumps(result.structured_content, ensure_ascii=False, indent=2))
    text = "\n\n".join(parts) or "(no output)"
    if len(text) > MAX_RESULT_CHARS:
        text = text[:MAX_RESULT_CHARS] + f"\n\n[… truncated, {len(text) - MAX_RESULT_CHARS} more characters]"
    return text, bool(result.is_error)


class McpManager:
    """Connections keyed by event loop (tests run several app instances) and server id."""

    def __init__(self) -> None:
        self._conns: dict[tuple[int, str], Connection] = {}
        self._locks: dict[tuple[int, str], asyncio.Lock] = {}

    def _key(self, server_id: str) -> tuple[int, str]:
        return id(asyncio.get_running_loop()), server_id

    async def connection(self, spec: ServerSpec) -> Connection:
        key = self._key(spec.id)
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            conn = self._conns.get(key)
            if conn is not None and conn.alive and conn.spec.signature == spec.signature:
                return conn
            if conn is not None:
                await conn.close()
            conn = Connection(spec)
            self._conns[key] = conn
            await conn.start()
            return conn

    async def list_tools(self, spec: ServerSpec) -> list[dict[str, Any]]:
        conn = await self.connection(spec)
        assert conn.client is not None
        tools: list[dict[str, Any]] = []
        cursor = None
        while True:
            params = types.PaginatedRequestParams(cursor=cursor) if cursor else None
            page = await conn.client.list_tools(params=params) if params else await conn.client.list_tools()
            for t in page.tools:
                tools.append(
                    {
                        "name": t.name,
                        "title": t.title or "",
                        "description": t.description or "",
                        "input_schema": t.input_schema or {},
                    }
                )
            cursor = page.next_cursor
            if not cursor:
                return tools

    async def call_tool(self, spec: ServerSpec, name: str, arguments: dict[str, Any]) -> tuple[str, bool]:
        conn = await self.connection(spec)
        assert conn.client is not None
        try:
            result = await asyncio.wait_for(conn.client.call_tool(name, arguments), spec.timeout_s)
        except TimeoutError as exc:
            raise McpError(f"'{name}' on '{spec.name}' timed out after {spec.timeout_s} s") from exc
        except Exception as exc:
            # The connection may be broken; drop it so the next call reconnects.
            await self.disconnect(spec.id)
            raise McpError(f"'{name}' on '{spec.name}' failed: {_describe(exc)}") from exc
        if not isinstance(result, types.CallToolResult):
            raise McpError(f"'{name}' asked for interactive input, which is not supported")
        return format_result(result)

    async def disconnect(self, server_id: str) -> None:
        conn = self._conns.pop(self._key(server_id), None)
        if conn is not None:
            await conn.close()

    def is_connected(self, server_id: str) -> bool:
        # Called from sync endpoints too (no running loop), so look at every loop's connections.
        return any(conn.alive for (_, sid), conn in self._conns.items() if sid == server_id)

    async def shutdown(self) -> None:
        loop_id = id(asyncio.get_running_loop())
        for key in [k for k in self._conns if k[0] == loop_id]:
            await self._conns.pop(key).close()


mcp_manager = McpManager()
