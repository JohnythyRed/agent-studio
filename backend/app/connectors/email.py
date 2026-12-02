"""E-mail connectors: agents send e-mails (with attachments from the room's workspace) from your mailbox over SMTP.

Gmail: smtp.gmail.com, port 465 (ssl) or 587 (starttls), the address as the user name and an app password
(Google account → Security → App passwords). Messages sent over Gmail's SMTP also appear in its Sent folder.
Sending needs your approval unless it is switched off on the connector (`config.approval`).
"""

import asyncio
import mimetypes
import re
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from pathlib import Path
from typing import Any

from .openapi import ConnectorError

SECURITY = ("ssl", "starttls", "none")
ADDRESS = re.compile(r"^[^@\s<>,;\"']+@[^@\s<>,;\"']+\.[^@\s<>,;\"']+$")
MAX_RECIPIENTS = 10
MAX_ATTACHMENTS = 10
DEFAULT_ATTACHMENT_MB = 15

# Tests collect messages here instead of talking to a server; None = a real SMTP server.
OUTBOX: list[dict[str, Any]] | None = None


def check_address(value: str) -> str:
    value = str(value or "").strip()
    if not ADDRESS.match(value) or len(value) > 254:
        raise ConnectorError(f"'{value}' is not a valid e-mail address")
    return value


def validate_config(raw: dict[str, Any]) -> dict[str, Any]:
    host = str(raw.get("host") or "").strip().lower()
    if not host or not re.match(r"^[a-z0-9.-]+$", host):
        raise ConnectorError("Enter the SMTP server (e.g. smtp.gmail.com)")
    security = raw.get("security") or "ssl"
    if security not in SECURITY:
        raise ConnectorError(f"Unknown security '{security}'")
    try:
        port = int(raw.get("port") or (465 if security == "ssl" else 587))
    except (TypeError, ValueError) as exc:
        raise ConnectorError("The port must be a number") from exc
    if not 0 < port < 65536:
        raise ConnectorError("The port must be between 1 and 65535")
    from_address = check_address(raw.get("from_address") or raw.get("username") or "")
    domains = raw.get("allowed_domains") or []
    if isinstance(domains, str):
        domains = re.split(r"[,\s]+", domains)
    try:
        max_mb = int(raw.get("max_attachment_mb") or DEFAULT_ATTACHMENT_MB)
    except (TypeError, ValueError):
        max_mb = DEFAULT_ATTACHMENT_MB
    out = {
        "host": host,
        "port": port,
        "security": security,
        "username": str(raw.get("username") or "").strip()[:254],
        "from_address": from_address,
        "from_name": str(raw.get("from_name") or "").strip()[:200],
        "signature": str(raw.get("signature") or "")[:2000],
        "bcc_self": bool(raw.get("bcc_self", False)),
        # Empty = any recipient; otherwise only addresses in these domains.
        "allowed_domains": sorted({d.strip().lower().lstrip("@") for d in domains if d and d.strip()}),
        "max_attachment_mb": max(1, min(max_mb, 25)),
        # Every e-mail waits for your approval unless this is switched off.
        "approval": bool(raw.get("approval", True)),
    }
    from .inbox import imap_config

    return imap_config(out, raw)


def recipients(value: Any, cfg: dict[str, Any]) -> list[str]:
    items = value if isinstance(value, list) else re.split(r"[,;]\s*", str(value or ""))
    out = [check_address(v) for v in items if str(v or "").strip()]
    if len(out) > MAX_RECIPIENTS:
        raise ConnectorError(f"At most {MAX_RECIPIENTS} recipients")
    allowed = cfg.get("allowed_domains") or []
    for addr in out:
        if allowed and addr.rsplit("@", 1)[1].lower() not in allowed:
            raise ConnectorError(f"Sending to {addr} is not allowed by this connector (allowed: {', '.join(allowed)})")
    return out


def build_message(
    cfg: dict[str, Any],
    to: list[str],
    subject: str,
    body: str,
    cc: list[str] | None = None,
    reply_to: str | None = None,
    attachments: list[Path] | None = None,
) -> EmailMessage:
    if not to:
        raise ConnectorError("Add at least one recipient")
    subject = " ".join(str(subject or "").split())[:250]
    if not subject:
        raise ConnectorError("The subject is empty")
    if not str(body or "").strip():
        raise ConnectorError("The message is empty")
    attachments = attachments or []
    if len(attachments) > MAX_ATTACHMENTS:
        raise ConnectorError(f"At most {MAX_ATTACHMENTS} attachments")
    limit = cfg["max_attachment_mb"] * 1024 * 1024
    if sum(p.stat().st_size for p in attachments) > limit:
        raise ConnectorError(f"The attachments are larger than {cfg['max_attachment_mb']} MB together")
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr((cfg["from_name"], cfg["from_address"]))
    msg["To"] = ", ".join(to)
    if cc:
        msg["Cc"] = ", ".join(cc)
    if reply_to:
        msg["Reply-To"] = check_address(reply_to)
    msg["Message-ID"] = make_msgid(domain=cfg["from_address"].rsplit("@", 1)[1])
    text = str(body).rstrip()
    if cfg.get("signature"):
        text += "\n\n" + cfg["signature"].rstrip()
    msg.set_content(text + "\n")
    for path in attachments:
        ctype, _ = mimetypes.guess_type(path.name)
        maintype, subtype = (ctype or "application/octet-stream").split("/", 1)
        msg.add_attachment(path.read_bytes(), maintype=maintype, subtype=subtype, filename=path.name)
    return msg


def _connect(cfg: dict[str, Any], password: str, allow_private: bool) -> smtplib.SMTP:
    from ..webhooks import is_private_url

    if not allow_private and is_private_url(f"smtp://{cfg['host']}"):
        raise ConnectorError("The SMTP server is on this machine or a private network")
    context = ssl.create_default_context()
    if cfg["security"] == "ssl":
        server: smtplib.SMTP = smtplib.SMTP_SSL(cfg["host"], cfg["port"], timeout=30, context=context)
    else:
        server = smtplib.SMTP(cfg["host"], cfg["port"], timeout=30)
        if cfg["security"] == "starttls":
            server.starttls(context=context)
    if cfg["username"]:
        server.login(cfg["username"], password)
    return server


def _send_sync(cfg: dict[str, Any], password: str, allow_private: bool, msg: EmailMessage) -> None:
    extra = [cfg["from_address"]] if cfg.get("bcc_self") else []
    rcpt = [a.strip() for h in ("To", "Cc") for a in str(msg.get(h) or "").split(",") if a.strip()] + extra
    if OUTBOX is not None:
        OUTBOX.append({"message": msg, "recipients": rcpt, "host": cfg["host"]})
        return
    try:
        server = _connect(cfg, password, allow_private)
        with server:
            server.send_message(msg, to_addrs=rcpt)
    except (OSError, smtplib.SMTPException) as exc:
        raise ConnectorError(f"SMTP: {exc}") from exc


async def send(cfg: dict[str, Any], password: str, allow_private: bool, msg: EmailMessage) -> str:
    await asyncio.to_thread(_send_sync, cfg, password, allow_private, msg)
    return str(msg["Message-ID"])


def _check_sync(cfg: dict[str, Any], password: str, allow_private: bool) -> str:
    if OUTBOX is not None:
        return f"OK – {cfg['host']} (test outbox)"
    try:
        server = _connect(cfg, password, allow_private)
        with server:
            server.noop()
    except (OSError, smtplib.SMTPException) as exc:
        raise ConnectorError(f"SMTP: {exc}") from exc
    return f"OK – signed in to {cfg['host']} as {cfg['username'] or cfg['from_address']}"


async def check(cfg: dict[str, Any], password: str, allow_private: bool) -> str:
    """Signs in to the server without sending anything."""
    return await asyncio.to_thread(_check_sync, cfg, password, allow_private)
