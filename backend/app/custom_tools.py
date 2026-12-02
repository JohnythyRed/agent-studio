"""Custom tools made without code: an HTTP request template or a Python function run in the code sandbox.

Safety rules (they hold whatever the tool's author or the model sends):
- The host of an HTTP tool is fixed by its author: placeholders may only fill the path, query, headers and body,
  and every value put into the URL is percent-encoded. The final URL must keep the template's scheme and host.
- Connections go through `GuardedBackend`, which resolves the host and refuses private, loopback, link-local and
  reserved addresses at connect time (no DNS-rebinding window), unless a server-level editor allowed private
  targets. Redirects are not followed, no proxy from the environment is used, responses are capped.
- Secrets ({{secret.name}}) are stored encrypted, never returned by the API, and wiped from results and errors.
- Python runs only in the sandbox container (no network, rlimits, the room's workspace) – never in the app.
- Arguments are validated against the tool's input schema before anything runs.
"""

import ipaddress
import json
import re
import socket
from typing import Any
from urllib.parse import quote, urlencode, urlsplit, urlunsplit

import anyio
import httpcore
import httpx
import jsonschema

from . import sandbox
from .models import CustomTool
from .security import decrypt_secret
from .tools.base import Tool, ToolContext, ToolError

NAME = re.compile(r"^[a-z][a-z0-9_]{2,47}$")
PARAM = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
PLACEHOLDER = re.compile(r"\{\{\s*(secret\.)?([A-Za-z_][A-Za-z0-9_]{0,63})\s*\}\}")
KINDS = ("http", "python")
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
BODY_TYPES = ("none", "json", "form", "text")
TYPES = ("string", "number", "integer", "boolean", "array")
FORBIDDEN_HEADERS = {"host", "content-length", "transfer-encoding", "connection", "cookie2", "te", "upgrade"}
MAX_RESPONSE_BYTES = 2_000_000
DEFAULT_CHARS = 20_000
MAX_CHARS = 100_000
RESULT_MARK = "__AGENT_STUDIO_RESULT__"
# Tests replace the network (the guard is then bypassed on purpose); None = the guarded network.
TRANSPORT: httpx.AsyncBaseTransport | None = None


class CustomToolError(ValueError):
    pass


# --- validation of a tool's definition ---------------------------------------------------------------------------


def check_params(raw: Any) -> list[dict]:
    if not isinstance(raw, list) or len(raw) > 40:
        raise CustomToolError("Inputs must be a list (at most 40)")
    out, names = [], set()
    for p in raw:
        if not isinstance(p, dict):
            raise CustomToolError("Invalid input")
        name = str(p.get("name") or "").strip()
        if not PARAM.match(name):
            raise CustomToolError(f"Invalid input name '{name}' (letters, digits, _)")
        if name in names:
            raise CustomToolError(f"Input '{name}' exists twice")
        names.add(name)
        kind = str(p.get("type") or "string")
        if kind not in TYPES:
            raise CustomToolError(f"Input '{name}': unknown type '{kind}'")
        enum = [str(x) for x in p.get("enum") or [] if str(x).strip()][:50] if kind == "string" else []
        out.append(
            {
                "name": name,
                "type": kind,
                "description": str(p.get("description") or "")[:500],
                "required": bool(p.get("required")),
                "enum": enum,
            }
        )
    return out


def schema_for(params: list[dict]) -> dict[str, Any]:
    props: dict[str, Any] = {}
    for p in params:
        spec: dict[str, Any] = {"type": p["type"]}
        if p["type"] == "array":
            spec["items"] = {"type": "string"}
        if p.get("enum"):
            spec["enum"] = p["enum"]
        if p.get("description"):
            spec["description"] = p["description"]
        props[p["name"]] = spec
    return {
        "type": "object",
        "properties": props,
        "required": [p["name"] for p in params if p.get("required")],
        "additionalProperties": False,
    }


def _rows(raw: Any, what: str) -> list[dict]:
    if raw in (None, ""):
        return []
    if not isinstance(raw, list) or len(raw) > 30:
        raise CustomToolError(f"{what}: a list of at most 30 rows")
    out = []
    for row in raw:
        if not isinstance(row, dict):
            raise CustomToolError(f"{what}: invalid row")
        name = str(row.get("name") or "").strip()
        if not name:
            continue
        if not re.fullmatch(r"[A-Za-z0-9_.\-\[\]]{1,100}", name):
            raise CustomToolError(f"{what}: invalid name '{name}'")
        out.append({"name": name, "value": str(row.get("value") or "")[:2000]})
    return out


def _known(text: str, params: set[str], secrets: set[str], where: str, allow_secrets: bool = True) -> None:
    for secret, name in PLACEHOLDER.findall(text or ""):
        if secret:
            if not allow_secrets:
                raise CustomToolError(f"{where}: secrets cannot be used here")
            if name not in secrets:
                raise CustomToolError(f"{where}: unknown secret '{name}'")
        elif name not in params:
            raise CustomToolError(f"{where}: unknown input '{name}'")


def template_host(url: str) -> tuple[str, str]:
    """Scheme and host:port of a URL template; placeholders must not touch them."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise CustomToolError("The URL must start with http:// or https:// and name a server")
    if "{{" in parts.netloc or "@" in parts.netloc:
        raise CustomToolError("The server part of the URL must be fixed (no placeholders, no user:password@)")
    return parts.scheme, parts.netloc.lower()


def check_config(kind: str, raw: Any, params: list[dict], secrets: set[str]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise CustomToolError("Invalid configuration")
    names = {p["name"] for p in params}
    if kind == "python":
        code = str(raw.get("code") or "")
        if not re.search(r"^def run\(\s*args\s*\)\s*(->[^:]+)?:", code, re.M):
            raise CustomToolError("The Python code must define: def run(args):")
        if len(code) > 50_000:
            raise CustomToolError("The code is too long (max 50 000 characters)")
        return {"code": code, "timeout": _int(raw.get("timeout"), 30, 1, 120, "timeout")}
    method = str(raw.get("method") or "GET").upper()
    if method not in METHODS:
        raise CustomToolError(f"Method must be one of {', '.join(METHODS)}")
    url = str(raw.get("url") or "").strip()
    template_host(url)
    _known(url, names, secrets, "URL", allow_secrets=False)
    query = _rows(raw.get("query"), "Query")
    headers = _rows(raw.get("headers"), "Headers")
    for h in headers:
        if h["name"].lower() in FORBIDDEN_HEADERS:
            raise CustomToolError(f"The header '{h['name']}' is set automatically")
    for row in query:
        _known(row["value"], names, secrets, f"Query '{row['name']}'")
    for row in headers:
        _known(row["value"], names, secrets, f"Header '{row['name']}'")
    form = _rows(raw.get("form"), "Form")
    for row in form:
        _known(row["value"], names, secrets, f"Form '{row['name']}'")
    body_type = str(raw.get("body_type") or "none")
    if body_type not in BODY_TYPES:
        raise CustomToolError(f"Body type must be one of {', '.join(BODY_TYPES)}")
    body = str(raw.get("body") or "")
    if len(body) > 20_000:
        raise CustomToolError("The body template is too long")
    if body_type == "json" and body.strip():
        try:
            json.loads(body)
        except ValueError as exc:
            raise CustomToolError(f"The JSON body template is not valid JSON: {exc}") from None
    if body_type in ("json", "text"):
        _known(body, names, secrets, "Body")
    return {
        "method": method,
        "url": url,
        "query": query,
        "headers": headers,
        "body_type": body_type if method != "GET" or body_type == "none" else "none",
        "body": body,
        "form": form,
        "result_path": str(raw.get("result_path") or "").strip()[:200],
        "timeout": _int(raw.get("timeout"), 20, 1, 60, "timeout"),
        "max_chars": _int(raw.get("max_chars"), DEFAULT_CHARS, 500, MAX_CHARS, "max_chars"),
    }


def _int(value: Any, default: int, lo: int, hi: int, what: str) -> int:
    if value in (None, ""):
        return default
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise CustomToolError(f"{what} must be a number") from None
    if not lo <= n <= hi:
        raise CustomToolError(f"{what} must be {lo}–{hi}")
    return n


def check_secret_names(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict) or len(raw) > 20:
        raise CustomToolError("Secrets: at most 20 {name: value}")
    out = {}
    for name, value in raw.items():
        if not PARAM.match(str(name)):
            raise CustomToolError(f"Invalid secret name '{name}'")
        out[str(name)] = str(value or "")[:4000]
    return out


# --- running -----------------------------------------------------------------------------------------------------


def _blocked(ip: str) -> bool:
    addr = ipaddress.ip_address(ip)
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_reserved
        or addr.is_multicast
        or addr.is_unspecified
    )


class GuardedBackend(httpcore.AnyIOBackend):
    """Connects only to public addresses: the check happens on the address actually connected to."""

    def __init__(self, allow_private: bool = False) -> None:
        self.allow_private = allow_private

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        try:
            infos = await anyio.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise httpcore.ConnectError(f"Cannot resolve {host}: {exc}") from exc
        addresses = [str(info[4][0]) for info in infos]
        if not addresses:
            raise httpcore.ConnectError(f"Cannot resolve {host}")
        if not self.allow_private and any(_blocked(a) for a in addresses):
            raise httpcore.ConnectError(f"{host} points to this machine or a private network – refused")
        return await super().connect_tcp(addresses[0], port, timeout, local_address, socket_options)


def guarded_transport(allow_private: bool) -> httpx.AsyncBaseTransport:
    if TRANSPORT is not None:
        return TRANSPORT
    transport = httpx.AsyncHTTPTransport(retries=0)
    transport._pool = httpcore.AsyncConnectionPool(
        ssl_context=httpx.create_ssl_context(), network_backend=GuardedBackend(allow_private)
    )
    return transport


def _value_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def render(text: str, args: dict[str, Any], secrets: dict[str, str], encode=None) -> str:
    def sub(m: re.Match) -> str:
        if m.group(1):
            value = secrets.get(m.group(2), "")
        else:
            value = _value_text(args.get(m.group(2)))
        return encode(value) if encode else value

    return PLACEHOLDER.sub(sub, text or "")


def render_json(node: Any, args: dict[str, Any], secrets: dict[str, str]) -> Any:
    """A JSON template: a string that is just "{{x}}" becomes the value itself (keeps numbers, lists …)."""
    if isinstance(node, str):
        m = PLACEHOLDER.fullmatch(node.strip())
        if m:
            return secrets.get(m.group(2), "") if m.group(1) else args.get(m.group(2))
        return render(node, args, secrets)
    if isinstance(node, list):
        return [render_json(x, args, secrets) for x in node]
    if isinstance(node, dict):
        return {k: render_json(v, args, secrets) for k, v in node.items()}
    return node


def build_request(cfg: dict[str, Any], args: dict[str, Any], secrets: dict[str, str]) -> dict[str, Any]:
    scheme, netloc = template_host(cfg["url"])
    url = render(cfg["url"], args, {}, encode=lambda v: quote(v, safe=""))
    parts = urlsplit(url)
    if parts.scheme != scheme or parts.netloc.lower() != netloc:
        raise ToolError("The request would leave the tool's server – refused")
    query = [(q["name"], render(q["value"], args, secrets)) for q in cfg.get("query") or []]
    query = [(k, v) for k, v in query if v != ""]
    if query:
        sep = "&" if parts.query else ""
        url = urlunsplit((parts.scheme, parts.netloc, parts.path, parts.query + sep + urlencode(query), ""))
    headers = {"User-Agent": "AgentStudio-CustomTool/1", "Accept": "application/json, text/plain, */*"}
    for h in cfg.get("headers") or []:
        value = render(h["value"], args, secrets)
        if "\n" in value or "\r" in value:
            raise ToolError(f"Invalid value for the header {h['name']}")
        if value:
            headers[h["name"]] = value
    req: dict[str, Any] = {"method": cfg["method"], "url": url, "headers": headers}
    body_type = cfg.get("body_type") or "none"
    if body_type == "json":
        template = json.loads(cfg["body"]) if cfg.get("body", "").strip() else {k: v for k, v in args.items()}
        req["json"] = render_json(template, args, secrets)
    elif body_type == "form":
        # Each field is rendered on its own: a value can never add fields.
        req["data"] = {f["name"]: render(f["value"], args, secrets) for f in cfg.get("form") or []}
    elif body_type == "text":
        req["content"] = render(cfg.get("body") or "", args, secrets).encode()
        headers.setdefault("Content-Type", "text/plain; charset=utf-8")
    return req


def _redact(text: str, secrets: dict[str, str]) -> str:
    for value in sorted({v for v in secrets.values() if len(v) >= 4}, key=len, reverse=True):
        text = text.replace(value, "[secret]")
    return text


def _pick(data: Any, path: str) -> Any:
    for part in [p for p in path.split(".") if p]:
        if isinstance(data, list) and part.isdigit():
            idx = int(part)
            data = data[idx] if idx < len(data) else None
        elif isinstance(data, dict):
            data = data.get(part)
        else:
            return None
    return data


async def run_http(tool: CustomTool, args: dict[str, Any]) -> str:
    cfg = tool.config or {}
    secrets = secrets_of(tool)
    req = build_request(cfg, args, secrets)
    try:
        async with httpx.AsyncClient(
            transport=guarded_transport(tool.allow_private),
            timeout=cfg.get("timeout") or 20,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            async with client.stream(**req) as resp:
                chunks, size = [], 0
                async for chunk in resp.aiter_bytes():
                    size += len(chunk)
                    if size > MAX_RESPONSE_BYTES:
                        break
                    chunks.append(chunk)
                raw = b"".join(chunks)
    except httpx.HTTPError as exc:
        raise ToolError(_redact(f"Request failed: {exc}", secrets)) from exc
    ctype = resp.headers.get("content-type", "")
    text = raw.decode(resp.encoding or "utf-8", errors="replace")
    body: str
    if "json" in ctype:
        try:
            data = json.loads(text)
            if cfg.get("result_path") and resp.status_code < 400:
                data = _pick(data, cfg["result_path"])
            body = json.dumps(data, ensure_ascii=False, indent=1)
        except ValueError:
            body = text
    elif ctype.startswith("text/") or "xml" in ctype or not raw:
        body = text
    else:
        body = f"[{len(raw)} bytes of {ctype}]"
    limit = cfg.get("max_chars") or DEFAULT_CHARS
    if len(body) > limit:
        body = body[:limit] + f"\n[… truncated, {len(body) - limit} more characters]"
    if size > MAX_RESPONSE_BYTES:
        body += "\n[… the response was larger than 2 MB and was cut]"
    out = _redact(f"HTTP {resp.status_code} {resp.reason_phrase}\n\n{body}", secrets)
    if 300 <= resp.status_code < 400:
        out += f"\n(redirect to {_redact(resp.headers.get('location', ''), secrets)} – not followed)"
    if resp.status_code >= 400:
        raise ToolError(out)
    return out


def python_script(code: str, args: dict[str, Any]) -> str:
    # The arguments travel as a JSON string literal: repr() of a str is always a valid, inert Python literal.
    return (
        "import json as _as_json\n"
        f"ARGS = _as_json.loads({json.dumps(args, ensure_ascii=False)!r})\n\n"
        f"{code}\n\n"
        "_as_result = run(ARGS)\n"
        f"print({RESULT_MARK!r} + _as_json.dumps(_as_result, ensure_ascii=False, default=str))\n"
    )


async def run_python(tool: CustomTool, args: dict[str, Any], ctx: ToolContext) -> str:
    cfg = tool.config or {}
    if not sandbox.configured():
        raise ToolError("Python tools need the code sandbox (docker compose) – it is not set up")
    try:
        result = await sandbox.execute(
            ctx.workspace, "python", python_script(cfg["code"], args), cfg.get("timeout") or 30
        )
    except sandbox.SandboxError as exc:
        raise ToolError(str(exc)) from exc
    stdout = str(result.get("stdout") or "")
    if RESULT_MARK in stdout and result.get("exit_code") == 0:
        log, _, value = stdout.rpartition(RESULT_MARK)
        try:
            pretty = json.dumps(json.loads(value.strip()), ensure_ascii=False, indent=1)
        except ValueError:
            pretty = value.strip()
        out = pretty if not log.strip() else f"{pretty}\n\n[output]\n{log.strip()}"
        return out[:MAX_CHARS]
    raise ToolError(sandbox.format_result(result)[:MAX_CHARS])


def secrets_of(tool: CustomTool) -> dict[str, str]:
    if not tool.secret:
        return {}
    try:
        return json.loads(decrypt_secret(tool.secret))
    except ValueError:
        return {}


def validate_args(tool: CustomTool, args: Any) -> dict[str, Any]:
    if not isinstance(args, dict):
        raise ToolError("Arguments must be an object")
    try:
        jsonschema.validate(args, schema_for(tool.params or []))
    except jsonschema.ValidationError as exc:
        raise ToolError(f"Invalid arguments: {exc.message}") from None
    return args


async def execute(tool: CustomTool, args: Any, ctx: ToolContext) -> str:
    args = validate_args(tool, args)
    if tool.kind == "python":
        return await run_python(tool, args, ctx)
    return await run_http(tool, args)


class CustomToolRuntime(Tool):
    """One custom tool as an agent tool (a snapshot of its row when the run started)."""

    def __init__(self, row: CustomTool) -> None:
        self.row = row
        self.name = row.name
        self.description = row.description or row.label or row.name
        self.parameters = schema_for(row.params or [])
        self.requires_approval_default = bool(row.requires_approval)
        self.label = {"cs": row.label or row.name, "en": row.label or row.name}

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        return await execute(self.row, args, ctx)


def runtime_for(db, entry_name: str) -> CustomToolRuntime | None:
    """`custom:<id>` from Agent.tools → the tool, if it still exists and is enabled."""
    if not entry_name.startswith("custom:"):
        return None
    row = db.get(CustomTool, entry_name.split(":", 1)[1])
    if row is None or not row.enabled:
        return None
    return CustomToolRuntime(snapshot(row))


def snapshot(row: CustomTool) -> CustomTool:
    """A detached copy: a run keeps the tool as it was when it started."""
    copy = CustomTool()
    for column in CustomTool.__table__.columns.keys():
        setattr(copy, column, getattr(row, column))
    return copy
