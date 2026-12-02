"""Connectors (APIs described by OpenAPI, databases, e-mail over SMTP): CRUD, test, operations. Area 'connectors'."""

import json
import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..access import Principal
from ..connectors import database, email, openapi
from ..connectors.openapi import ConnectorError
from ..connectors.tools import ApiOperationTool, operation_settings, read_secret
from ..db import get_db
from ..models import Agent, Connector
from ..security import encrypt_secret
from ..webhooks import is_private_url
from .auth import current, require_auth

router = APIRouter(prefix="/api/connectors", tags=["connectors"], dependencies=[Depends(require_auth)])

NAME_RE = re.compile(r"^[a-z0-9_]{2,30}$")


class ConnectorIn(BaseModel):
    name: str
    description: str = Field("", max_length=2000)
    kind: str
    config: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True
    # OpenAPI: the description itself (JSON/YAML text) or a URL to download it from (config.spec_url).
    spec_text: str | None = Field(None, max_length=openapi.MAX_SPEC_BYTES)
    # Secret values: None keeps the stored ones. {"value", "username"} for APIs, {"password"} for databases.
    secret: dict[str, str] | None = None


class OperationsIn(BaseModel):
    operations: dict[str, dict[str, bool]]


class TestIn(BaseModel):
    operation: str | None = None
    arguments: dict[str, Any] = Field(default_factory=dict)
    sql: str | None = None


def _get(db: Session, cid: str, p: Principal, level: str = "view") -> Connector:
    c = db.get(Connector, cid)
    if c is None or not p.can("connectors", "view", cid):
        raise HTTPException(404, "Connector not found")
    p.require("connectors", level, cid)
    return c


def _out(db: Session, c: Connector, detail: bool = False) -> dict[str, Any]:
    secret = read_secret(c)
    used_by = [
        {"agent_id": a.id, "agent": a.name, "room_id": a.room_id}
        for a in db.scalars(select(Agent))
        if any(e.get("connector_id") == c.id for e in a.connectors or [])
    ]
    out = {
        "id": c.id,
        "name": c.name,
        "description": c.description,
        "kind": c.kind,
        "config": {k: v for k, v in (c.config or {}).items() if k != "operations"},
        "enabled": c.enabled,
        "allow_private": c.allow_private,
        "has_secret": bool(secret.get("value") or secret.get("password")),
        "secret_username": secret.get("username", ""),
        "last_error": c.last_error,
        "created_at": c.created_at,
        "updated_at": c.updated_at,
        "used_by": used_by,
    }
    if c.kind == "openapi":
        ops = openapi.operations(c.spec or {})
        out["title"] = ((c.spec or {}).get("info") or {}).get("title", "")
        out["operation_count"] = len(ops)
        if detail:
            out["operations"] = []
            for op in ops:
                enabled, approval = operation_settings(c, op)
                out["operations"].append(
                    {
                        "id": op["id"],
                        "method": op["method"],
                        "path": op["path"],
                        "summary": op["summary"],
                        "write": op["write"],
                        "enabled": enabled,
                        "approval": approval,
                        "tool": ApiOperationTool(c, op, approval).name,
                        "parameters": op["schema"],
                    }
                )
    return out


async def _apply(db: Session, c: Connector, body: ConnectorIn, p: Principal) -> None:
    if not NAME_RE.match(body.name):
        raise HTTPException(400, "The name may contain only a-z, 0-9 and _ (2–30 characters); it forms tool names")
    clash = db.scalar(select(Connector).where(Connector.name == body.name, Connector.id != (c.id or "")))
    if clash is not None:
        raise HTTPException(400, f"A connector named '{body.name}' already exists")
    if c.kind and c.kind != body.kind:
        raise HTTPException(400, "The type of a connector cannot be changed")
    may_private = p.server_level()
    secret = read_secret(c)
    if body.secret is not None:
        secret = {**secret, **{k: v for k, v in body.secret.items() if v is not None}}
    try:
        if body.kind == "openapi":
            config = dict(body.config)
            spec_url = str(config.get("spec_url") or "").strip()
            if body.spec_text:
                c.spec = openapi.parse_spec(body.spec_text)
            elif spec_url and (spec_url != (c.config or {}).get("spec_url") or not c.spec):
                c.spec = await openapi.fetch_spec(spec_url, may_private)
            if not c.spec:
                raise ConnectorError("Upload the OpenAPI description or enter its URL")
            base_url = str(config.get("base_url") or "").strip() or openapi.default_base_url(c.spec, spec_url)
            openapi.check_url(base_url, True)
            auth = config.get("auth") or {"type": "none"}
            if auth.get("type") not in openapi.AUTH_TYPES:
                raise ConnectorError(f"Unknown authentication '{auth.get('type')}'")
            private = is_private_url(base_url)
            config = {
                "base_url": base_url,
                "spec_url": spec_url,
                "auth": {"type": auth["type"], "name": str(auth.get("name") or "")[:100]},
                "operations": (c.config or {}).get("operations") or {},
            }
        elif body.kind == "database":
            config = database.validate_config(body.config)
            private = config["dialect"] != "sqlite" and is_private_url(f"http://{config['host']}")
        elif body.kind == "email":
            config = email.validate_config(body.config)
            private = is_private_url(f"smtp://{config['host']}")
        else:
            raise ConnectorError("Unknown connector type")
    except ConnectorError as exc:
        raise HTTPException(400, str(exc)) from exc
    target = config.get("base_url") or config.get("host")
    previous = (c.config or {}).get("base_url") or (c.config or {}).get("host")
    approved = c.allow_private and target == previous  # set up earlier by someone who manages the app
    if private and not (may_private or approved):
        raise HTTPException(
            400, "Connecting to this machine or the local network is reserved for people who manage the app"
        )
    c.allow_private = bool(private)
    c.name, c.description, c.kind, c.config, c.enabled = body.name, body.description, body.kind, config, body.enabled
    c.secret = encrypt_secret(json.dumps(secret)) if secret else None
    c.last_error = None
    database.forget(c.id or "")


@router.get("")
def list_connectors(p: Principal = Depends(current), db: Session = Depends(get_db)):
    rows = db.scalars(select(Connector).order_by(Connector.name))
    return [_out(db, c) for c in rows if p.can("connectors", "view", c.id)]


@router.post("", status_code=201)
async def create(body: ConnectorIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    p.require("connectors", "edit")
    c = Connector(kind="")
    await _apply(db, c, body, p)
    db.add(c)
    db.commit()
    return _out(db, c, detail=True)


@router.get("/{cid}")
def get_connector(cid: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    return _out(db, _get(db, cid, p), detail=True)


@router.put("/{cid}")
async def update(cid: str, body: ConnectorIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    c = _get(db, cid, p, "edit")
    await _apply(db, c, body, p)
    db.commit()
    return _out(db, c, detail=True)


@router.put("/{cid}/operations")
def set_operations(cid: str, body: OperationsIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """Which operations agents may use and which need approval."""
    c = _get(db, cid, p, "edit")
    known = {op["id"] for op in openapi.operations(c.spec or {})}
    ops = dict((c.config or {}).get("operations") or {})
    for op_id, settings in body.operations.items():
        if op_id in known:
            ops[op_id] = {k: bool(v) for k, v in settings.items() if k in ("enabled", "approval")}
    c.config = {**(c.config or {}), "operations": ops}
    db.commit()
    return _out(db, c, detail=True)


@router.delete("/{cid}", status_code=204)
def delete(cid: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    c = _get(db, cid, p, "edit")
    for agent in db.scalars(select(Agent)):
        if any(e.get("connector_id") == cid for e in agent.connectors or []):
            agent.connectors = [e for e in agent.connectors if e.get("connector_id") != cid]
    database.forget(cid)
    db.delete(c)
    db.commit()


@router.post("/{cid}/test")
async def test(cid: str, body: TestIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """Databases: the schema, or one query. APIs: one call of a reading operation (or any, for editors).
    E-mail: signs in to the SMTP server (nothing is sent)."""
    c = _get(db, cid, p, "edit")
    try:
        if c.kind == "email":
            result = await email.check(
                email.validate_config(c.config or {}), read_secret(c).get("password") or "", c.allow_private
            )
        elif c.kind == "database":
            config = database.validate_config(c.config or {})
            engine = database.engine_for(c.id, config, str(read_secret(c).get("password") or ""))
            if body.sql:
                columns, rows, truncated = await database.run_query(engine, config, body.sql, 50)
                result = database.as_markdown(columns, rows, truncated)
            else:
                result = await database.schema(engine)
        else:
            ops = {op["id"]: op for op in openapi.operations(c.spec or {})}
            if body.operation not in ops:
                raise ConnectorError("Choose an operation to try")
            op = ops[body.operation]
            result = await openapi.call(
                (c.config or {}).get("base_url", ""),
                op,
                body.arguments,
                (c.config or {}).get("auth") or {},
                read_secret(c),
                c.allow_private,
            )
        c.last_error = None
        db.commit()
        return {"ok": True, "result": result}
    except ConnectorError as exc:
        c.last_error = str(exc)[:2000]
        db.commit()
        return {"ok": False, "result": str(exc)}
