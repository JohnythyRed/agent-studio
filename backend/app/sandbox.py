"""Client of the code sandbox container (sandbox/server.py), reached over a unix socket."""

from pathlib import Path
from typing import Any

import httpx

from .config import get_settings


class SandboxError(Exception):
    pass


def socket_for(network: bool) -> Path | None:
    settings = get_settings()
    return settings.sandbox_net_socket if network else settings.sandbox_socket


def configured() -> bool:
    return get_settings().sandbox_socket is not None


async def _request(sock: Path, method: str, path: str, timeout: float, **kw) -> dict[str, Any]:
    if not sock.exists():
        raise SandboxError(f"The code sandbox is not running (no socket at {sock})")
    transport = httpx.AsyncHTTPTransport(uds=str(sock))
    try:
        async with httpx.AsyncClient(transport=transport, timeout=timeout) as client:
            resp = await client.request(method, f"http://sandbox{path}", **kw)
    except httpx.HTTPError as exc:
        raise SandboxError(f"The code sandbox did not answer: {exc}") from exc
    data = resp.json()
    if resp.status_code != 200:
        raise SandboxError(data.get("error") or f"Sandbox error {resp.status_code}")
    return data


async def execute(workspace: Path, language: str, code: str, timeout: int, network: bool = False) -> dict[str, Any]:
    sock = socket_for(network)
    if sock is None:
        raise SandboxError(
            "The sandbox with internet access is not set up (docker compose --profile sandbox-net up -d)"
            if network
            else "The code sandbox is not set up (AGENT_STUDIO_SANDBOX_SOCKET)"
        )
    # "<building id>/<room id>" inside the folder the sandbox gets (data/workspaces).
    name = workspace.resolve().relative_to(get_settings().workspaces_root.resolve()).as_posix()
    body = {"workspace": name, "language": language, "code": code, "timeout": timeout}
    return await _request(sock, "POST", "/run", timeout + 15, json=body)


async def status() -> dict[str, Any]:
    out: dict[str, Any] = {"configured": configured()}
    for key, network in (("sandbox", False), ("network_sandbox", True)):
        sock = socket_for(network)
        if sock is None:
            out[key] = None
            continue
        try:
            out[key] = {"ok": True, **await _request(sock, "GET", "/health", 5)}
        except SandboxError as exc:
            out[key] = {"ok": False, "error": str(exc)}
    return out


def format_result(result: dict[str, Any]) -> str:
    if result.get("timed_out"):
        head = f"Timed out after {result.get('duration', 0):.0f} s (the process was killed)"
    else:
        head = f"exit code: {result.get('exit_code')}"
    parts = [head]
    if result.get("stdout"):
        parts.append("stdout:\n" + result["stdout"])
    if result.get("stderr"):
        parts.append("stderr:\n" + result["stderr"])
    return "\n".join(parts)
