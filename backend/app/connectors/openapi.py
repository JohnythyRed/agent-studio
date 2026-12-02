"""OpenAPI connectors: every operation of an API description becomes a tool.

Supports OpenAPI 3.x and Swagger 2.0 (JSON or YAML). Parameters (path, query, header) and a JSON
request body become the tool's arguments; local $refs are resolved. Operations that change data
(POST, PUT, PATCH, DELETE) need approval by default.
"""

import json
import re
from typing import Any
from urllib.parse import quote, urljoin, urlparse

import httpx
import yaml

from ..webhooks import is_private_url, valid_url

METHODS = ("get", "post", "put", "patch", "delete")
WRITE_METHODS = {"post", "put", "patch", "delete"}
MAX_OPERATIONS = 300
MAX_SPEC_BYTES = 10 * 1024 * 1024
MAX_RESPONSE_CHARS = 20_000
TIMEOUT = 30
AUTH_TYPES = ("none", "bearer", "header", "query", "basic")


class ConnectorError(Exception):
    pass


def parse_spec(data: bytes | str) -> dict[str, Any]:
    text = data.decode("utf-8", errors="replace") if isinstance(data, bytes) else data
    try:
        spec = json.loads(text)
    except ValueError:
        try:
            spec = yaml.safe_load(text)
        except yaml.YAMLError as exc:
            raise ConnectorError(f"Not a valid OpenAPI document (JSON or YAML): {exc}") from exc
    if not isinstance(spec, dict) or not ("openapi" in spec or "swagger" in spec):
        raise ConnectorError("The document is not an OpenAPI/Swagger description (no 'openapi' or 'swagger' key)")
    if not isinstance(spec.get("paths"), dict) or not spec["paths"]:
        raise ConnectorError("The description has no paths")
    return spec


async def fetch_spec(url: str, allow_private: bool) -> dict[str, Any]:
    check_url(url, allow_private)
    async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False) as client:
        resp = await client.get(url, headers={"Accept": "application/json, application/yaml, */*"})
    if resp.status_code >= 400:
        raise ConnectorError(f"Cannot download the description: HTTP {resp.status_code}")
    if len(resp.content) > MAX_SPEC_BYTES:
        raise ConnectorError("The description is larger than 10 MB")
    return parse_spec(resp.content)


def check_url(url: str, allow_private: bool) -> None:
    if not valid_url(url):
        raise ConnectorError(f"Invalid URL '{url}'")
    if not allow_private and is_private_url(url):
        raise ConnectorError(f"'{url}' points to this machine or a private network")


def default_base_url(spec: dict[str, Any], spec_url: str = "") -> str:
    if spec.get("servers"):
        url = str(spec["servers"][0].get("url") or "")
        for name, var in (spec["servers"][0].get("variables") or {}).items():
            url = url.replace("{" + name + "}", str(var.get("default", "")))
        return urljoin(spec_url, url) if spec_url and not urlparse(url).scheme else url
    if spec.get("host"):  # Swagger 2.0
        scheme = (spec.get("schemes") or ["https"])[0]
        return f"{scheme}://{spec['host']}{spec.get('basePath', '')}"
    return spec_url.rsplit("/", 1)[0] if spec_url else ""


def _resolve(spec: dict[str, Any], node: Any, refs: int = 0, nesting: int = 0) -> Any:
    """Inlines local $refs (#/components/…, #/definitions/…). Only followed $refs count towards the ref limit
    (so recursive schemas end), plain nesting has its own, much higher limit."""
    if refs > 8 or nesting > 64:
        return {"type": "object"}
    if isinstance(node, dict):
        if "$ref" in node and isinstance(node["$ref"], str) and node["$ref"].startswith("#/"):
            target: Any = spec
            for part in node["$ref"][2:].split("/"):
                target = target.get(part.replace("~1", "/").replace("~0", "~"), {}) if isinstance(target, dict) else {}
            return _resolve(spec, target, refs + 1, nesting + 1)
        return {k: _resolve(spec, v, refs, nesting + 1) for k, v in node.items() if k not in ("example", "examples", "xml")}
    if isinstance(node, list):
        return [_resolve(spec, v, refs, nesting + 1) for v in node]
    return node


def _slug(text: str) -> str:
    return re.sub(r"_+", "_", re.sub(r"[^a-zA-Z0-9]+", "_", text)).strip("_").lower()


def operations(spec: dict[str, Any]) -> list[dict[str, Any]]:
    """Every operation as {id, method, path, summary, description, parameters (JSON schema), write}."""
    ops: list[dict[str, Any]] = []
    used: set[str] = set()
    for path, item in spec.get("paths", {}).items():
        if not isinstance(item, dict):
            continue
        shared = item.get("parameters") or []
        for method in METHODS:
            op = item.get(method)
            if not isinstance(op, dict):
                continue
            op_id = _slug(op.get("operationId") or f"{method}_{path}")[:48] or f"{method}_op"
            base, n = op_id, 2
            while op_id in used:
                op_id, n = f"{base}_{n}", n + 1
            used.add(op_id)
            props: dict[str, Any] = {}
            required: list[str] = []
            params = []
            for raw in [*shared, *(op.get("parameters") or [])]:
                p = _resolve(spec, raw)
                if not isinstance(p, dict) or p.get("in") not in ("path", "query", "header") or not p.get("name"):
                    if isinstance(p, dict) and p.get("in") == "body" and p.get("schema"):  # Swagger 2.0 body
                        props["body"] = {**_resolve(spec, p["schema"]), "description": p.get("description", "Body")}
                        if p.get("required"):
                            required.append("body")
                    continue
                key = p["name"]
                inline = {k: p[k] for k in ("type", "enum", "format") if k in p}  # Swagger 2.0 style
                schema = dict(p.get("schema") or inline or {"type": "string"})
                if p.get("description"):
                    schema["description"] = str(p["description"])[:300]
                props[key] = schema
                params.append({"name": key, "in": p["in"]})
                if p.get("required") or p["in"] == "path":
                    required.append(key)
            body = (op.get("requestBody") or {}) if isinstance(op.get("requestBody"), dict) else {}
            body = _resolve(spec, body)
            content = body.get("content") or {}
            json_type = next((ct for ct in content if "json" in ct), None)
            if json_type and content[json_type].get("schema"):
                props["body"] = {**content[json_type]["schema"], "description": body.get("description") or "JSON body"}
                if body.get("required"):
                    required.append("body")
            summary = str(op.get("summary") or "").strip()
            ops.append(
                {
                    "id": op_id,
                    "method": method.upper(),
                    "path": path,
                    "summary": summary,
                    "description": str(op.get("description") or "").strip()[:800],
                    "params": params,
                    "body": "body" in props,
                    "schema": {"type": "object", "properties": props, "required": sorted(set(required))},
                    "write": method in WRITE_METHODS,
                }
            )
            if len(ops) >= MAX_OPERATIONS:
                return ops
    return ops


def apply_auth(auth: dict[str, Any], secret: dict[str, Any], headers: dict, query: dict) -> httpx.Auth | None:
    kind = auth.get("type", "none")
    value = str(secret.get("value") or "")
    if kind == "bearer" and value:
        headers["Authorization"] = f"Bearer {value}"
    elif kind == "header" and value:
        headers[str(auth.get("name") or "X-API-Key")] = value
    elif kind == "query" and value:
        query[str(auth.get("name") or "api_key")] = value
    elif kind == "basic":
        return httpx.BasicAuth(str(secret.get("username") or ""), value)
    return None


async def call(
    base_url: str,
    op: dict[str, Any],
    args: dict[str, Any],
    auth: dict[str, Any],
    secret: dict[str, Any],
    allow_private: bool,
    transport: httpx.AsyncBaseTransport | None = None,
) -> str:
    path = op["path"]
    query: dict[str, Any] = {}
    headers: dict[str, str] = {"Accept": "application/json, text/plain, */*", "User-Agent": "AgentStudio-Connector/1"}
    for p in op["params"]:
        if p["name"] not in args or args[p["name"]] is None:
            continue
        value = args[p["name"]]
        if p["in"] == "path":
            path = path.replace("{" + p["name"] + "}", quote(str(value), safe=""))
        elif p["in"] == "query":
            query[p["name"]] = value if not isinstance(value, (dict, list)) else json.dumps(value)
        elif p["name"].lower() not in ("authorization", "cookie", "host"):
            headers[p["name"]] = str(value)
    if "{" in path:
        raise ConnectorError(f"Missing path parameters for {op['path']}")
    url = base_url.rstrip("/") + "/" + path.lstrip("/")
    check_url(url, allow_private)
    client_auth = apply_auth(auth, secret, headers, query)
    kwargs: dict[str, Any] = {"params": query, "headers": headers}
    if op.get("body") and args.get("body") is not None:
        kwargs["json"] = args["body"]
    async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False, transport=transport, auth=client_auth) as c:
        try:
            resp = await c.request(op["method"], url, **kwargs)
        except httpx.HTTPError as exc:
            raise ConnectorError(f"Request failed: {exc}") from exc
    ctype = resp.headers.get("content-type", "")
    if "json" in ctype:
        try:
            body = json.dumps(resp.json(), ensure_ascii=False, indent=1)
        except ValueError:
            body = resp.text
    elif ctype.startswith("text/") or "xml" in ctype or not resp.content:
        body = resp.text
    else:
        body = f"[{len(resp.content)} bytes of {ctype}]"
    if len(body) > MAX_RESPONSE_CHARS:
        body = body[:MAX_RESPONSE_CHARS] + f"\n[… truncated, {len(body) - MAX_RESPONSE_CHARS} more characters]"
    text = f"HTTP {resp.status_code} {resp.reason_phrase}\n\n{body}"
    if resp.status_code >= 400:
        raise ConnectorError(text)
    return text
