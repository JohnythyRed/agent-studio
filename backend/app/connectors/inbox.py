"""Reading incoming e-mail over IMAP (optional part of an e-mail connector): replies to outreach, enquiries,
invoices sent to a dedicated address.

The connector's config gets `imap_host` (+ `imap_port`, default 993 SSL, `imap_folder`, default INBOX); the
login is the same user name and password as for SMTP. The folder is opened read-only, so the mailbox itself is
not changed (nothing is marked as read or deleted). The app remembers the last UID it handed to an agent per
connector and folder (`app_settings["imap_last_uid:<connector>:<folder>"]`), so each message is processed once.
Attachments (PDF, images, XML, ISDOC …) are saved to the room's workspace under mail/<uid>/.
Tests set INBOX to a list of raw messages (bytes) instead of a server.
"""

import asyncio
import email
import imaplib
import re
import ssl
from email import policy
from email.utils import parseaddr, parsedate_to_datetime
from pathlib import Path
from typing import Any

from bs4 import BeautifulSoup

from .openapi import ConnectorError

INBOX: list[bytes] | None = None
MAX_MESSAGES = 30
MAX_TEXT = 8000
MAX_ATTACHMENT = 15 * 1024 * 1024
SAFE_NAME = re.compile(r"[^\w.\-]+")


def imap_config(cfg: dict[str, Any], raw: dict[str, Any]) -> dict[str, Any]:
    host = str(raw.get("imap_host") or "").strip().lower()
    if host and not re.match(r"^[a-z0-9.-]+$", host):
        raise ConnectorError("Enter the IMAP server (e.g. imap.gmail.com)")
    try:
        port = int(raw.get("imap_port") or 993)
    except (TypeError, ValueError) as exc:
        raise ConnectorError("The IMAP port must be a number") from exc
    folder = str(raw.get("imap_folder") or "INBOX").strip()[:200] or "INBOX"
    return {**cfg, "imap_host": host, "imap_port": port, "imap_folder": folder}


def _text_of(msg: email.message.EmailMessage) -> str:
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    content = part.get_content()
    if part.get_content_type() == "text/html":
        content = BeautifulSoup(content, "html.parser").get_text("\n")
    lines = [line.rstrip() for line in str(content).splitlines()]
    return "\n".join(line for line in lines if line.strip())[:MAX_TEXT]


def parse(raw: bytes, uid: int, workspace: Path | None) -> dict[str, Any]:
    msg = email.message_from_bytes(raw, policy=policy.default)
    name, address = parseaddr(str(msg.get("From") or ""))
    try:
        date = parsedate_to_datetime(str(msg.get("Date"))).isoformat()
    except (TypeError, ValueError):
        date = ""
    files = []
    for part in msg.iter_attachments():
        filename = SAFE_NAME.sub("_", part.get_filename() or f"priloha-{len(files) + 1}")[:120]
        data = part.get_payload(decode=True) or b""
        if not data or len(data) > MAX_ATTACHMENT:
            continue
        if workspace is not None:
            target = workspace / "mail" / str(uid) / filename
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            files.append(f"mail/{uid}/{filename}")
        else:
            files.append(filename)
    return {
        "uid": uid,
        "message_id": str(msg.get("Message-ID") or ""),
        "in_reply_to": str(msg.get("In-Reply-To") or ""),
        "from_name": name,
        "from": address.lower(),
        "subject": str(msg.get("Subject") or ""),
        "date": date,
        "text": _text_of(msg),
        "attachments": files,
    }


def fetch(
    cfg: dict[str, Any], password: str, allow_private: bool, after_uid: int, limit: int
) -> list[tuple[int, bytes]]:
    """(uid, raw message) of messages with a UID above after_uid, oldest first."""
    if INBOX is not None:
        return [(i + 1, raw) for i, raw in enumerate(INBOX) if i + 1 > after_uid][:limit]
    from ..webhooks import is_private_url

    if not cfg.get("imap_host"):
        raise ConnectorError("This e-mail connector has no IMAP server (imap_host) – it can only send")
    if not allow_private and is_private_url(f"imap://{cfg['imap_host']}"):
        raise ConnectorError("The IMAP server is on this machine or a private network")
    try:
        server = imaplib.IMAP4_SSL(
            cfg["imap_host"], cfg["imap_port"], ssl_context=ssl.create_default_context(), timeout=30
        )
        try:
            server.login(cfg["username"] or cfg["from_address"], password)
            status, _ = server.select(f'"{cfg["imap_folder"]}"', readonly=True)
            if status != "OK":
                raise ConnectorError(f"Folder {cfg['imap_folder']} does not exist")
            _, data = server.uid("search", None, f"UID {after_uid + 1}:*")
            uids = sorted(int(u) for u in (data[0] or b"").split() if int(u) > after_uid)[:limit]
            out = []
            for uid in uids:
                _, parts = server.uid("fetch", str(uid), "(BODY.PEEK[])")
                raw = next((p[1] for p in parts if isinstance(p, tuple)), b"")
                out.append((uid, raw))
            return out
        finally:
            try:
                server.logout()
            except (OSError, imaplib.IMAP4.error):
                pass
    except (OSError, imaplib.IMAP4.error) as exc:
        raise ConnectorError(f"IMAP: {exc}") from exc


async def new_messages(
    connector_id: str, cfg: dict[str, Any], password: str, allow_private: bool, workspace: Path, limit: int, peek: bool
) -> list[dict[str, Any]]:
    from ..db import SessionLocal
    from ..settings_store import get_setting, set_setting

    key = f"imap_last_uid:{connector_id}:{cfg.get('imap_folder', 'INBOX')}"
    with SessionLocal() as db:
        last = int(get_setting(db, key) or 0)
    raw = await asyncio.to_thread(fetch, cfg, password, allow_private, last, min(limit, MAX_MESSAGES))
    items = [parse(data, uid, workspace) for uid, data in raw]
    if items and not peek:
        with SessionLocal() as db:
            set_setting(db, key, max(i["uid"] for i in items))
    return items
