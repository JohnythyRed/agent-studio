"""Agent tools built from connectors: api_<connector>_<operation>, db_<connector>_query / _schema."""

import json
from typing import Any

from sqlalchemy.orm import Session

from ..models import Agent, Connector
from ..security import decrypt_secret
from ..tools.base import Tool, ToolContext, ToolError, safe_path, truncate
from . import database, email, openapi
from .openapi import ConnectorError


def read_secret(c: Connector) -> dict[str, Any]:
    if not c.secret:
        return {}
    try:
        return json.loads(decrypt_secret(c.secret))
    except ValueError:
        return {}


def operation_settings(c: Connector, op: dict[str, Any]) -> tuple[bool, bool]:
    """(enabled, needs approval) of an operation: changing operations need approval unless switched off."""
    cfg = ((c.config or {}).get("operations") or {}).get(op["id"]) or {}
    return bool(cfg.get("enabled", True)), bool(cfg.get("approval", op["write"]))


def _tool_name(prefix: str, connector: str, rest: str) -> str:
    return f"{prefix}_{connector}_{rest}"[:64]


class ApiOperationTool(Tool):
    def __init__(self, c: Connector, op: dict[str, Any], approval: bool, transport=None) -> None:
        self.connector_name = c.name
        self.base_url = (c.config or {}).get("base_url") or ""
        self.auth = (c.config or {}).get("auth") or {"type": "none"}
        self.secret = read_secret(c)
        self.allow_private = c.allow_private
        self.op = op
        self.transport = transport
        self.name = _tool_name("api", c.name, op["id"])
        summary = op["summary"] or op["description"][:200] or f"{op['method']} {op['path']}"
        self.description = f"[API {c.name}] {op['method']} {op['path']} – {summary}"
        if op["description"] and op["description"] != summary:
            self.description += f"\n{op['description'][:600]}"
        self.parameters = op["schema"]
        self.requires_approval_default = approval
        self.label = {"cs": f"{c.name}: {summary[:60]}", "en": f"{c.name}: {summary[:60]}"}

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        try:
            return await openapi.call(
                self.base_url, self.op, args, self.auth, self.secret, self.allow_private, self.transport
            )
        except ConnectorError as exc:
            raise ToolError(str(exc)) from exc


class DbQueryTool(Tool):
    def __init__(self, c: Connector) -> None:
        self.connector_id = c.id
        self.config = database.validate_config(c.config or {})
        self.password = str(read_secret(c).get("password") or "")
        self.name = _tool_name("db", c.name, "query")
        self.description = (
            f"[Database {c.name}, {self.config['dialect']}, read-only] Run one SQL query (SELECT/WITH) and get the "
            f"rows as a table (at most {self.config['max_rows']}). {c.description or ''} "
            "Look at the tables with the _schema tool first. Set save_csv to also store the full result as a CSV file "
            "in the workspace (e.g. for a chart with Python)."
        ).strip()
        self.parameters = {
            "type": "object",
            "properties": {
                "sql": {"type": "string", "description": "One reading SQL statement"},
                "max_rows": {"type": "integer", "minimum": 1, "maximum": self.config["max_rows"]},
                "save_csv": {"type": "string", "description": "Optional workspace path, e.g. data/sales.csv"},
            },
            "required": ["sql"],
        }
        self.requires_approval_default = False
        self.label = {"cs": f"Databáze {c.name}: dotaz", "en": f"Database {c.name}: query"}

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        try:
            engine = database.engine_for(self.connector_id, self.config, self.password)
            columns, rows, truncated = await database.run_query(engine, self.config, args["sql"], args.get("max_rows"))
        except ConnectorError as exc:
            raise ToolError(str(exc)) from exc
        out = database.as_markdown(columns, rows, truncated)
        if args.get("save_csv") and columns:
            target = safe_path(ctx.workspace, str(args["save_csv"]))
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(database.as_csv(columns, rows), encoding="utf-8")
            out += f"\n\nSaved as {args['save_csv']}."
        return out


class DbSchemaTool(Tool):
    def __init__(self, c: Connector) -> None:
        self.connector_id = c.id
        self.config = database.validate_config(c.config or {})
        self.password = str(read_secret(c).get("password") or "")
        self.name = _tool_name("db", c.name, "schema")
        self.description = (
            f"[Database {c.name}] List the tables with their columns, or the details of one table "
            "(columns, types, keys)."
        )
        self.parameters = {"type": "object", "properties": {"table": {"type": "string"}}}
        self.requires_approval_default = False
        self.label = {"cs": f"Databáze {c.name}: struktura", "en": f"Database {c.name}: schema"}

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        try:
            engine = database.engine_for(self.connector_id, self.config, self.password)
            return await database.schema(engine, args.get("table"))
        except ConnectorError as exc:
            raise ToolError(str(exc)) from exc


class EmailSendTool(Tool):
    def __init__(self, c: Connector) -> None:
        self.config = email.validate_config(c.config or {})
        self.password = str(read_secret(c).get("password") or "")
        self.allow_private = c.allow_private
        self.name = _tool_name("mail", c.name, "send")
        sender = self.config["from_address"]
        self.description = (
            f"[E-mail {c.name}] Send an e-mail from {sender}. The body is plain text (no Markdown); a signature "
            "is added automatically if the connector has one. Attach files from the room's workspace by their "
            "paths (e.g. cv/acme.pdf). Returns the Message-ID. "
            + ("Every e-mail waits for the user's approval. " if self.config["approval"] else "")
            + (c.description or "")
        ).strip()
        self.parameters = {
            "type": "object",
            "properties": {
                "to": {"type": "array", "items": {"type": "string"}, "description": "Recipient addresses"},
                "cc": {"type": "array", "items": {"type": "string"}},
                "subject": {"type": "string"},
                "body": {"type": "string", "description": "Plain-text message"},
                "attachments": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Workspace paths of files to attach",
                },
                "reply_to": {"type": "string"},
            },
            "required": ["to", "subject", "body"],
        }
        self.requires_approval_default = self.config["approval"]
        self.label = {"cs": f"E-mail {c.name}: odeslat", "en": f"E-mail {c.name}: send"}

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        try:
            to = email.recipients(args.get("to"), self.config)
            cc = email.recipients(args.get("cc") or [], self.config)
            files = []
            for rel in args.get("attachments") or []:
                path = safe_path(ctx.workspace, str(rel))
                if not path.is_file():
                    raise ToolError(f"Attachment '{rel}' does not exist in the workspace")
                files.append(path)
            msg = email.build_message(
                self.config, to, args.get("subject", ""), args.get("body", ""), cc, args.get("reply_to"), files
            )
            message_id = await email.send(self.config, self.password, self.allow_private, msg)
        except ConnectorError as exc:
            raise ToolError(str(exc)) from exc
        names = ", ".join(p.name for p in files) or "none"
        return f"Sent to {', '.join(to + cc)}. Attachments: {names}. Message-ID: {message_id}"


class EmailInboxTool(Tool):
    """New messages in the connector's IMAP folder (connectors/inbox.py)."""

    def __init__(self, c: Connector) -> None:
        self.config = email.validate_config(c.config or {})
        if not self.config.get("imap_host"):
            raise ConnectorError("no IMAP")
        self.connector_id = c.id
        self.password = str(read_secret(c).get("password") or "")
        self.allow_private = c.allow_private
        self.name = _tool_name("mail", c.name, "inbox")
        self.description = (
            f"[E-mail {c.name}] New messages in {self.config['imap_folder']} of {self.config['from_address']} that "
            "no agent has seen yet, oldest first: sender, subject, date, text, Message-ID / In-Reply-To (to match "
            "replies to sent e-mails) and attachments saved in the workspace (mail/<uid>/…). Each message is "
            "returned once; peek=true looks without moving on. The mailbox itself is not changed. "
            + (c.description or "")
        ).strip()
        self.parameters = {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": 30},
                "peek": {"type": "boolean"},
            },
        }
        self.label = {"cs": f"E-mail {c.name}: nová pošta", "en": f"E-mail {c.name}: inbox"}

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        from .inbox import new_messages

        try:
            items = await new_messages(
                self.connector_id,
                self.config,
                self.password,
                self.allow_private,
                ctx.workspace,
                int(args.get("limit") or 10),
                bool(args.get("peek")),
            )
        except ConnectorError as exc:
            raise ToolError(str(exc)) from exc
        if not items:
            return "No new messages."
        return truncate(json.dumps(items, ensure_ascii=False, indent=1), 60000)


def agent_connector_tools(db: Session, agent: Agent) -> list[tuple[Tool, bool]]:
    out: list[tuple[Tool, bool]] = []
    for entry in agent.connectors or []:
        c = db.get(Connector, entry.get("connector_id"))
        if c is None or not c.enabled:
            continue
        allowed = entry.get("tools")  # None = all enabled
        if c.kind == "database":
            try:
                tools: list[Tool] = [DbSchemaTool(c), DbQueryTool(c)]
            except ConnectorError:
                continue
            out.extend((t, False) for t in tools if allowed is None or t.name.rsplit("_", 1)[-1] in allowed)
            continue
        if c.kind == "email":
            try:
                tool = EmailSendTool(c)
            except ConnectorError:
                continue
            if allowed is None or "send" in allowed:
                out.append((tool, tool.requires_approval_default))
            try:
                inbox = EmailInboxTool(c)
                if allowed is None or "inbox" in allowed:
                    out.append((inbox, False))
            except ConnectorError:
                pass
            continue
        for op in openapi.operations(c.spec or {}):
            enabled, approval = operation_settings(c, op)
            if not enabled or (allowed is not None and op["id"] not in allowed):
                continue
            out.append((ApiOperationTool(c, op, approval), approval))
    return out
