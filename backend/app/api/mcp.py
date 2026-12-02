"""MCP servers: configuration, tool discovery, test calls and logs."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..access import Principal
from ..db import get_db
from ..mcp.client import McpError, ServerSpec, log_path, mcp_manager, tail_log
from ..mcp.config import merge_secret_values, read_secrets, slug, tool_name, write_secrets
from ..mcp.presets import PRESETS
from ..models import Agent, McpServer, utcnow
from .auth import current, require_auth
from .schemas import McpCallIn, McpServerIn, McpServerOut

router = APIRouter(prefix="/api/mcp", tags=["mcp"], dependencies=[Depends(require_auth)])


def _get(db: Session, server_id: str, p: Principal, level: str = "view") -> McpServer:
    server = db.get(McpServer, server_id)
    if server is None or not p.can("mcp", "view", server_id):
        raise HTTPException(404, "MCP server not found")
    p.require("mcp", level, server_id)
    return server


def _out(db: Session, server: McpServer) -> McpServerOut:
    secrets = read_secrets(server)
    agent_ids = [a.id for a in db.scalars(select(Agent)) if any(e.get("server_id") == server.id for e in a.mcp or [])]
    return McpServerOut(
        id=server.id,
        name=server.name,
        description=server.description,
        transport=server.transport,
        command=server.command,
        args=server.args or [],
        url=server.url,
        env_keys=sorted(secrets["env"]),
        header_keys=sorted(secrets["headers"]),
        enabled=server.enabled,
        approval_default=server.approval_default,
        tool_overrides=server.tool_overrides or {},
        tools=[{**t, "model_name": tool_name(server.name, t["name"])} for t in server.tools_cache or []],
        tools_refreshed_at=server.tools_refreshed_at,
        last_error=server.last_error,
        timeout_s=server.timeout_s,
        connected=mcp_manager.is_connected(server.id),
        tool_prefix=tool_name(server.name, ""),
        agent_ids=agent_ids,
        created_at=server.created_at,
        updated_at=server.updated_at,
    )


def _apply(db: Session, server: McpServer, body: McpServerIn, p: Principal) -> None:
    if body.transport == "stdio" and not p.server_level("mcp", "edit"):
        # A stdio server runs a command on this machine: only in trusted buildings (or by the alpha admin).
        raise HTTPException(403, "Command (stdio) servers run on the server – only in a trusted building")
    for other in db.scalars(select(McpServer).where(McpServer.id != (server.id or ""))):
        if slug(other.name) == slug(body.name):
            raise HTTPException(400, f"Name too similar to existing server '{other.name}'")
    if body.transport == "stdio" and not body.command.strip():
        raise HTTPException(400, "A command is required for stdio servers")
    if body.transport == "http" and not body.url.strip().startswith(("http://", "https://")):
        raise HTTPException(400, "A valid http(s) URL is required")
    current = read_secrets(server) if server.secrets_enc else {"env": {}, "headers": {}}
    write_secrets(
        server,
        merge_secret_values(current["env"], body.env),
        merge_secret_values(current["headers"], body.headers),
    )
    server.name = body.name.strip()
    server.description = body.description
    server.transport = body.transport
    server.command = body.command.strip()
    server.args = [a for a in body.args if a.strip() != ""]
    server.url = body.url.strip()
    server.enabled = body.enabled
    server.approval_default = body.approval_default
    server.tool_overrides = {k: v.model_dump() for k, v in body.tool_overrides.items()}
    server.timeout_s = body.timeout_s


@router.get("/presets")
def presets():
    return PRESETS


@router.get("", response_model=list[McpServerOut])
def list_servers(p: Principal = Depends(current), db: Session = Depends(get_db)):
    servers = db.scalars(select(McpServer).order_by(McpServer.name))
    return [_out(db, s) for s in servers if p.can("mcp", "view", s.id)]


@router.post("", response_model=McpServerOut, status_code=201)
def create_server(body: McpServerIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    p.require("mcp", "edit")  # a stdio server runs a command on this machine: an admin-level right
    server = McpServer()
    _apply(db, server, body, p)
    db.add(server)
    db.commit()
    return _out(db, server)


@router.get("/{server_id}", response_model=McpServerOut)
def get_server(server_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    return _out(db, _get(db, server_id, p))


@router.put("/{server_id}", response_model=McpServerOut)
async def update_server(
    server_id: str, body: McpServerIn, p: Principal = Depends(current), db: Session = Depends(get_db)
):
    server = _get(db, server_id, p, "edit")
    _apply(db, server, body, p)
    db.commit()
    if not server.enabled:
        await mcp_manager.disconnect(server.id)
    return _out(db, server)


@router.delete("/{server_id}", status_code=204)
async def delete_server(server_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    server = _get(db, server_id, p, "edit")
    await mcp_manager.disconnect(server.id)
    for agent in db.scalars(select(Agent)):
        if any(e.get("server_id") == server_id for e in agent.mcp or []):
            agent.mcp = [e for e in agent.mcp if e.get("server_id") != server_id]
    db.delete(server)
    db.commit()
    log_path(server_id).unlink(missing_ok=True)


@router.post("/{server_id}/refresh", response_model=McpServerOut)
async def refresh_tools(server_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """Connect (or reconnect) and fetch the current tool list."""
    server = _get(db, server_id, p, "edit")
    spec = ServerSpec.from_row(server)
    try:
        await mcp_manager.disconnect(server.id)
        tools = await mcp_manager.list_tools(spec)
    except McpError as exc:
        server.last_error = str(exc)
        db.commit()
        logs = tail_log(server.id, 20)
        raise HTTPException(400, f"{exc}\n\n{logs}".strip()) from exc
    server.tools_cache = tools
    server.tools_refreshed_at = utcnow()
    server.last_error = None
    db.commit()
    return _out(db, server)


@router.post("/{server_id}/call")
async def test_call(server_id: str, body: McpCallIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """Call one tool directly – for checking a server's setup."""
    server = _get(db, server_id, p, "edit")
    try:
        text, is_error = await mcp_manager.call_tool(ServerSpec.from_row(server), body.tool, body.arguments)
    except McpError as exc:
        return {"ok": False, "content": str(exc)}
    return {"ok": not is_error, "content": text}


@router.get("/{server_id}/logs")
def logs(server_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    _get(db, server_id, p)
    return {"log": tail_log(server_id, 200)}
