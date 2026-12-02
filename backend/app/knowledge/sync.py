"""Synced sources of a knowledge base: a folder on disk, web pages (URLs / sitemap), RSS/Atom, Google Drive.

A sync lists the source's items, fetches new or changed ones, stores them as ordinary documents
(`KBDocument.source_id/source_key`) and queues them for indexing; items gone from the source are
removed. Unchanged items are skipped by their version marker (mtime, Drive modifiedTime) or hash.
"""

import asyncio
import fnmatch
import hashlib
import json
import logging
import re
import xml.etree.ElementTree as ET
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote, urldefrag, urljoin, urlparse

import httpx
from bs4 import BeautifulSoup
from sqlalchemy import select

from .. import buildings
from ..config import get_settings
from ..db import SessionLocal
from ..models import KBDocument, KBSource, KnowledgeBase
from ..security import decrypt_secret, encrypt_secret
from ..webhooks import is_private_url, valid_url
from .extract import SUPPORTED
from .ingest import file_path, ingest_manager

log = logging.getLogger(__name__)

KINDS = ("folder", "web", "rss", "gdrive")
MAX_ITEM_BYTES = 50 * 1024 * 1024
MAX_PAGE_BYTES = 10 * 1024 * 1024
MAX_ITEMS = 2000
MAX_WEB_PAGES = 500
MIN_INTERVAL_MINUTES = 5
TICK_SECONDS = 60
USER_AGENT = "AgentStudio-Sync/1"

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_DRIVE_API = "https://www.googleapis.com/drive/v3"
GOOGLE_SCOPE = "https://www.googleapis.com/auth/drive.readonly"
# Google-native files are exported; everything else is downloaded if its type is supported.
GOOGLE_EXPORTS = {
    "application/vnd.google-apps.document": ("text/markdown", ".md"),
    "application/vnd.google-apps.spreadsheet": ("text/csv", ".csv"),
    "application/vnd.google-apps.presentation": ("text/plain", ".txt"),
}
GOOGLE_FOLDER = "application/vnd.google-apps.folder"


class SyncError(Exception):
    pass


# Tests swap in an httpx.MockTransport; None = the network.
TRANSPORT: httpx.AsyncBaseTransport | None = None


def http_client(**kw) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=TRANSPORT, timeout=30, headers={"User-Agent": USER_AGENT}, **kw)


@dataclass
class Item:
    key: str  # stable id within the source (relative path, URL, Drive file id)
    name: str  # file name; its extension decides how the text is extracted
    version: str  # changes with the content; "" = unknown (compare by hash)
    fetch: Callable[[], Awaitable[bytes]]


# --- config validation ------------------------------------------------------------------


def sync_roots() -> list[Path]:
    settings = get_settings()
    settings.sync_dir.mkdir(parents=True, exist_ok=True)
    # Extra folders of the server (AGENT_STUDIO_SYNC_ROOTS) only for trusted buildings.
    extra = settings.sync_roots if buildings.current().trusted else []
    return [p.resolve() for p in [settings.sync_dir, *extra]]


def resolve_folder(path: str) -> Path:
    """The folder, if it lies inside an allowed sync root. Relative paths are relative to <data>/sync."""
    if not path.strip():
        raise SyncError("Enter a folder")
    roots = sync_roots()
    candidate = Path(path.strip()).expanduser()
    if not candidate.is_absolute():
        candidate = roots[0] / candidate
    candidate = candidate.resolve()
    if not any(candidate == r or r in candidate.parents for r in roots):
        allowed = ", ".join(str(r) for r in roots)
        raise SyncError(f"The folder must be inside an allowed sync folder ({allowed}); see AGENT_STUDIO_SYNC_ROOTS")
    if not candidate.is_dir():
        raise SyncError(f"Folder '{candidate}' does not exist")
    return candidate


def drive_folder_id(value: str) -> str:
    value = value.strip()
    m = re.search(r"/folders/([\w-]+)", value) or re.search(r"[?&]id=([\w-]+)", value)
    folder = m.group(1) if m else value
    if not re.fullmatch(r"[\w-]{3,200}", folder):
        raise SyncError("Enter a Google Drive folder link or id")
    return folder


def source_urls(kind: str, config: dict[str, Any]) -> list[str]:
    if kind == "web":
        return [*config.get("urls", []), *([config["sitemap"]] if config.get("sitemap") else [])]
    if kind == "rss":
        return [config.get("url", "")]
    return []


def validate_config(kind: str, config: dict[str, Any]) -> dict[str, Any]:
    """Cleaned config for the kind; raises SyncError."""
    if kind not in KINDS:
        raise SyncError(f"Unknown source type '{kind}'")
    keep = bool(config.get("delete_missing", True))
    if kind == "folder":
        resolve_folder(str(config.get("path") or ""))
        patterns = [p.strip() for p in config.get("patterns") or [] if str(p).strip()][:20]
        return {
            "path": str(config["path"]).strip(),
            "recursive": bool(config.get("recursive", True)),
            "patterns": patterns,
            "delete_missing": keep,
        }
    if kind == "web":
        urls = [str(u).strip() for u in config.get("urls") or [] if str(u).strip()][:100]
        sitemap = str(config.get("sitemap") or "").strip()
        if not urls and not sitemap:
            raise SyncError("Enter at least one URL or a sitemap")
        for u in [*urls, *([sitemap] if sitemap else [])]:
            if not valid_url(u):
                raise SyncError(f"Invalid URL '{u}'")
        max_pages = int(config.get("max_pages") or 50)
        return {
            "urls": urls,
            "sitemap": sitemap,
            "crawl": bool(config.get("crawl", False)),
            "max_pages": max(1, min(max_pages, MAX_WEB_PAGES)),
            "delete_missing": keep,
        }
    if kind == "rss":
        url = str(config.get("url") or "").strip()
        if not valid_url(url):
            raise SyncError("Enter the feed URL")
        return {
            "url": url,
            "max_items": max(1, min(int(config.get("max_items") or 50), 500)),
            "full_page": bool(config.get("full_page", False)),
            "delete_missing": bool(config.get("delete_missing", False)),  # old items leave feeds
        }
    client_id = str(config.get("client_id") or "").strip()
    if not client_id:
        raise SyncError("Enter the OAuth client ID")
    return {
        "folder_id": drive_folder_id(str(config.get("folder_id") or "")),
        "client_id": client_id,
        "recursive": bool(config.get("recursive", True)),
        "delete_missing": keep,
    }


def read_secret(source: KBSource) -> dict[str, Any]:
    if not source.secret:
        return {}
    try:
        return json.loads(decrypt_secret(source.secret))
    except ValueError:
        return {}


def write_secret(source: KBSource, data: dict[str, Any]) -> None:
    data = {k: v for k, v in data.items() if v}
    source.secret = encrypt_secret(json.dumps(data)) if data else None


def refresh_next_sync(source: KBSource, now: datetime | None = None) -> None:
    now = now or datetime.now(UTC)
    source.next_sync_at = (
        now + timedelta(minutes=source.interval_minutes) if source.enabled and source.interval_minutes else None
    )


# --- HTTP -----------------------------------------------------------------------------------


async def http_get(http: httpx.AsyncClient, url: str, allow_private: bool, limit: int = MAX_PAGE_BYTES, **kw):
    """GET following redirects by hand, so no hop can lead to a private address unless allowed."""
    for _ in range(6):
        if not valid_url(url):
            raise SyncError(f"Invalid URL '{url}'")
        if not allow_private and is_private_url(url):
            raise SyncError(f"'{url}' points to a private network address")
        async with http.stream("GET", url, follow_redirects=False, **kw) as resp:
            if resp.is_redirect and "location" in resp.headers:
                url = urljoin(url, resp.headers["location"])
                continue
            if resp.status_code >= 400:
                raise SyncError(f"{url}: HTTP {resp.status_code}")
            chunks, size = [], 0
            async for chunk in resp.aiter_bytes():
                size += len(chunk)
                if size > limit:
                    raise SyncError(f"{url}: larger than {limit // (1024 * 1024)} MB")
                chunks.append(chunk)
            return url, resp.headers.get("content-type", ""), b"".join(chunks)
    raise SyncError(f"{url}: too many redirects")


def _slug(text: str, fallback: str = "page") -> str:
    slug = re.sub(r"[^\w.-]+", "-", text, flags=re.UNICODE).strip("-.")[:120]
    return slug or fallback


def _name_for(url: str, content_type: str) -> str:
    parsed = urlparse(url)
    base = _slug(f"{parsed.hostname}{parsed.path}".rstrip("/"), "page")
    ext = Path(parsed.path).suffix.lower()
    ct = content_type.split(";")[0].strip().lower()
    by_type = {
        "application/pdf": ".pdf",
        "text/plain": ".txt",
        "text/markdown": ".md",
        "text/csv": ".csv",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    }
    if ct in by_type:
        ext = by_type[ct]
    elif ext not in SUPPORTED or ext in (".html", ".htm") or "html" in ct:
        ext = ".html"
    return base if base.lower().endswith(ext) else base + ext


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_sitemap(data: bytes) -> tuple[list[str], list[str]]:
    """(page URLs, nested sitemap URLs)."""
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise SyncError(f"Invalid sitemap: {exc}") from exc
    locs = [(el.text or "").strip() for el in root.iter() if _local(el.tag) == "loc" and (el.text or "").strip()]
    return ([], locs) if _local(root.tag) == "sitemapindex" else (locs, [])


def page_links(base_url: str, html: bytes) -> list[str]:
    """Links of a page that stay on the same host and under the same path."""
    base = urlparse(base_url)
    prefix = base.path.rsplit("/", 1)[0] + "/"
    out = []
    for a in BeautifulSoup(html, "html.parser").find_all("a", href=True):
        url = urldefrag(urljoin(base_url, a["href"]))[0]
        u = urlparse(url)
        if u.scheme in ("http", "https") and u.hostname == base.hostname and u.path.startswith(prefix):
            out.append(url)
    return out


# --- connectors -------------------------------------------------------------------------------


async def list_folder(source: KBSource, http: httpx.AsyncClient) -> list[Item]:
    cfg = source.config
    root = resolve_folder(cfg["path"])
    patterns = cfg.get("patterns") or []
    walker = root.rglob("*") if cfg.get("recursive", True) else root.glob("*")
    items = []
    for path in sorted(walker):
        rel = path.relative_to(root).as_posix()
        if any(part.startswith(".") for part in Path(rel).parts) or not path.is_file():
            continue
        if path.suffix.lower() not in SUPPORTED:
            continue
        if patterns and not any(fnmatch.fnmatch(rel, p) or fnmatch.fnmatch(path.name, p) for p in patterns):
            continue
        real = path.resolve()
        if real != root and root not in real.parents:
            continue  # a symlink pointing outside the folder
        stat = real.stat()
        if stat.st_size > MAX_ITEM_BYTES:
            continue

        async def fetch(p: Path = real) -> bytes:
            return await asyncio.to_thread(p.read_bytes)

        items.append(Item(key=rel, name=rel, version=f"{stat.st_mtime_ns}:{stat.st_size}", fetch=fetch))
        if len(items) >= MAX_ITEMS:
            break
    return items


def _fetched(data: bytes) -> Callable[[], Awaitable[bytes]]:
    async def fetch() -> bytes:
        return data

    return fetch


async def list_web(source: KBSource, http: httpx.AsyncClient) -> list[Item]:
    cfg, allow = source.config, bool(source.config.get("allow_private"))
    max_pages = cfg.get("max_pages", 50)
    pages: list[str] = list(cfg.get("urls") or [])
    if cfg.get("sitemap"):
        queue, seen_maps = [cfg["sitemap"]], set()
        while queue and len(seen_maps) < 20:
            sm = queue.pop(0)
            if sm in seen_maps:
                continue
            seen_maps.add(sm)
            _, _, data = await http_get(http, sm, allow)
            found, nested = parse_sitemap(data)
            pages += found
            queue += nested
    items: list[Item] = []
    seen: set[str] = set()
    seeds = set(cfg.get("urls") or [])
    while pages and len(items) < max_pages:
        url = urldefrag(pages.pop(0))[0]
        if url in seen:
            continue
        seen.add(url)
        try:
            final, ctype, data = await http_get(http, url, allow)
        except (SyncError, httpx.HTTPError) as exc:
            log.info("Sync %s: skipping %s (%s)", source.id, url, exc)
            continue
        if cfg.get("crawl") and url in seeds and "html" in ctype:
            pages += [u for u in page_links(final, data) if u not in seen]
        items.append(Item(key=url, name=_name_for(final, ctype), version="", fetch=_fetched(data)))
    return items


def _text(el: ET.Element | None) -> str:
    return (el.text or "").strip() if el is not None else ""


def _child(entry: ET.Element, *names: str) -> ET.Element | None:
    for child in entry:
        if _local(child.tag) in names:
            return child
    return None


def parse_feed(data: bytes) -> list[dict[str, str]]:
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise SyncError(f"Invalid feed: {exc}") from exc
    entries = [el for el in root.iter() if _local(el.tag) in ("item", "entry")]
    out = []
    for e in entries:
        link_el = _child(e, "link")
        link = _text(link_el) or (link_el.get("href", "") if link_el is not None else "")
        content = ""
        for child in e:
            if _local(child.tag) in ("encoded", "content"):
                content = child.text or ""
        summary = _text(_child(e, "description", "summary"))
        out.append(
            {
                "id": _text(_child(e, "guid", "id")) or link,
                "title": _text(_child(e, "title")),
                "link": link,
                "date": _text(_child(e, "pubDate", "updated", "published", "date")),
                "html": content or summary,
            }
        )
    return [o for o in out if o["id"]]


async def list_rss(source: KBSource, http: httpx.AsyncClient) -> list[Item]:
    cfg, allow = source.config, bool(source.config.get("allow_private"))
    _, _, data = await http_get(http, cfg["url"], allow)
    items = []
    for entry in parse_feed(data)[: cfg.get("max_items", 50)]:
        name = _slug(entry["title"] or entry["id"], "item")
        if cfg.get("full_page") and entry["link"]:

            async def fetch(link: str = entry["link"]) -> bytes:
                return (await http_get(http, link, allow))[2]

            items.append(Item(key=entry["id"], name=name + ".html", version=entry["date"], fetch=fetch))
            continue
        text = BeautifulSoup(entry["html"], "html.parser").get_text("\n").strip()
        md = "\n\n".join(x for x in (f"# {entry['title']}", entry["link"], entry["date"], text) if x.strip("# "))
        items.append(Item(key=entry["id"], name=name + ".md", version=entry["date"], fetch=_fetched(md.encode())))
    return items


async def google_token(http: httpx.AsyncClient, client_id: str, secret: dict[str, Any]) -> str:
    if not secret.get("refresh_token"):
        raise SyncError("Google Drive is not connected yet – click 'Connect Google account'")
    resp = await http.post(
        GOOGLE_TOKEN_URL,
        data={
            "client_id": client_id,
            "client_secret": secret.get("client_secret", ""),
            "refresh_token": secret["refresh_token"],
            "grant_type": "refresh_token",
        },
    )
    if resp.status_code != 200:
        raise SyncError(f"Google refused the stored authorization ({resp.status_code}) – connect the account again")
    return resp.json()["access_token"]


async def list_gdrive(source: KBSource, http: httpx.AsyncClient) -> list[Item]:
    cfg = source.config
    token = await google_token(http, cfg["client_id"], read_secret(source))
    headers = {"Authorization": f"Bearer {token}"}
    items: list[Item] = []
    folders = [(cfg["folder_id"], "")]
    while folders and len(items) < MAX_ITEMS:
        folder, prefix = folders.pop(0)
        page_token = None
        while True:
            params = {
                "q": f"'{folder}' in parents and trashed = false",
                "fields": "nextPageToken, files(id, name, mimeType, modifiedTime, size, md5Checksum)",
                "pageSize": "200",
                "supportsAllDrives": "true",
                "includeItemsFromAllDrives": "true",
            }
            if page_token:
                params["pageToken"] = page_token
            resp = await http.get(f"{GOOGLE_DRIVE_API}/files", params=params, headers=headers)
            if resp.status_code != 200:
                raise SyncError(f"Google Drive: HTTP {resp.status_code} {resp.text[:200]}")
            body = resp.json()
            for f in body.get("files", []):
                mime, name = f.get("mimeType", ""), f.get("name", "file")
                if mime == GOOGLE_FOLDER:
                    if cfg.get("recursive", True) and prefix.count("/") < 6:
                        folders.append((f["id"], f"{prefix}{name}/"))
                    continue
                if mime in GOOGLE_EXPORTS:
                    export, ext = GOOGLE_EXPORTS[mime]
                    url = f"{GOOGLE_DRIVE_API}/files/{quote(f['id'])}/export"
                    params_f = {"mimeType": export}
                    filename = name if name.lower().endswith(ext) else name + ext
                elif Path(name).suffix.lower() in SUPPORTED and int(f.get("size") or 0) <= MAX_ITEM_BYTES:
                    url = f"{GOOGLE_DRIVE_API}/files/{quote(f['id'])}"
                    params_f = {"alt": "media", "supportsAllDrives": "true"}
                    filename = name
                else:
                    continue

                async def fetch(url: str = url, params_f: dict = params_f) -> bytes:
                    r = await http.get(url, params=params_f, headers=headers)
                    if r.status_code != 200:
                        raise SyncError(f"Google Drive download: HTTP {r.status_code}")
                    return r.content

                version = f.get("md5Checksum") or f.get("modifiedTime") or ""
                items.append(Item(key=f["id"], name=prefix + filename, version=version, fetch=fetch))
            page_token = body.get("nextPageToken")
            if not page_token:
                break
    return items


CONNECTORS: dict[str, Callable[[KBSource, httpx.AsyncClient], Awaitable[list[Item]]]] = {
    "folder": list_folder,
    "web": list_web,
    "rss": list_rss,
    "gdrive": list_gdrive,
}


# --- sync ---------------------------------------------------------------------------------------


async def sync_source(source_id: str) -> dict[str, int]:
    """One sync of a source; returns the stats (also stored on the source)."""
    stats = {"items": 0, "added": 0, "updated": 0, "unchanged": 0, "removed": 0, "failed": 0}
    with SessionLocal() as db:
        source = db.get(KBSource, source_id)
        if source is None:
            raise SyncError("Source not found")
        kb = db.get(KnowledgeBase, source.kb_id)
        if kb is None or kb.kind == "memory":
            raise SyncError("Memory bases cannot sync documents")
        source.status, source.last_error = "syncing", None
        db.commit()
        error = None
        try:
            async with http_client() as http:
                items = await CONNECTORS[source.kind](source, http)
                await _apply(db, source, items, stats)
        except (SyncError, httpx.HTTPError, OSError, ValueError) as exc:
            db.rollback()
            error = str(exc) or type(exc).__name__
        except Exception as exc:
            db.rollback()
            log.exception("Sync of %s failed", source_id)
            error = f"Internal error: {type(exc).__name__}: {exc}"
        source = db.get(KBSource, source_id)
        if source is not None:
            now = datetime.now(UTC)
            source.status, source.last_error = ("error", error) if error else ("ok", None)
            source.stats, source.last_sync_at = stats, now
            refresh_next_sync(source, now)
            db.commit()
    return stats


async def _apply(db, source: KBSource, items: list[Item], stats: dict[str, int]) -> None:
    existing = {
        d.source_key: d for d in db.scalars(select(KBDocument).where(KBDocument.source_id == source.id)) if d.source_key
    }
    seen: set[str] = set()
    for item in items:
        if item.key in seen:
            continue
        seen.add(item.key)
        stats["items"] += 1
        doc = existing.pop(item.key, None)
        if doc is not None and item.version and (doc.meta or {}).get("source_version") == item.version:
            stats["unchanged"] += 1
            continue
        try:
            data = await item.fetch()
        except (SyncError, httpx.HTTPError, OSError) as exc:
            log.info("Sync %s: cannot fetch %s (%s)", source.id, item.key, exc)
            stats["failed"] += 1
            continue
        if not data or len(data) > MAX_ITEM_BYTES:
            stats["failed"] += 1
            continue
        digest = hashlib.sha256(data).hexdigest()
        meta_extra = {"source_version": item.version, "source_name": source.name or source.kind}
        if doc is not None and doc.sha256 == digest:
            doc.meta = {**(doc.meta or {}), **meta_extra}
            stats["unchanged"] += 1
            db.commit()
            continue
        if doc is None:
            doc = KBDocument(kb_id=source.kb_id, source_id=source.id, source_key=item.key, filename="", sha256="")
            db.add(doc)
            stats["added"] += 1
        else:
            file_path(doc.kb_id, doc.id, doc.filename).unlink(missing_ok=True)
            stats["updated"] += 1
        doc.filename = item.name[:500]
        doc.size, doc.sha256 = len(data), digest
        doc.status, doc.progress, doc.error = "pending", 0.0, None
        doc.meta = {**(doc.meta or {}), **meta_extra}
        db.flush()
        file_path(doc.kb_id, doc.id, doc.filename).write_bytes(data)
        db.commit()
        ingest_manager.enqueue(doc.id)
    if source.config.get("delete_missing", True):
        for doc in existing.values():
            file_path(doc.kb_id, doc.id, doc.filename).unlink(missing_ok=True)
            db.delete(doc)
            stats["removed"] += 1
        db.commit()


class SyncManager:
    """Runs syncs in the background (one at a time per source) and fires the periodic ones."""

    def __init__(self) -> None:
        self._running: dict[str, asyncio.Task] = {}
        self._loops: dict[int, asyncio.Task] = {}

    def is_running(self, source_id: str) -> bool:
        task = self._running.get(source_id)
        return task is not None and not task.done()

    def start(self, source_id: str) -> bool:
        if self.is_running(source_id):
            return False
        task = asyncio.create_task(sync_source(source_id))
        self._running[source_id] = task
        task.add_done_callback(lambda _t: self._running.pop(source_id, None))
        return True

    async def wait(self, source_id: str) -> None:
        task = self._running.get(source_id)
        if task:
            await asyncio.gather(task, return_exceptions=True)

    def mark_interrupted(self) -> None:
        """Sources of the current building that were syncing when the app stopped."""
        with SessionLocal() as db:
            for s in db.scalars(select(KBSource).where(KBSource.status == "syncing")):
                s.status, s.last_error = "error", "Interrupted by an app restart"
            db.commit()

    def start_loop(self) -> None:
        loop = asyncio.get_running_loop()
        task = self._loops.get(id(loop))
        if task is None or task.done():
            self._loops[id(loop)] = loop.create_task(self._loop())

    async def stop(self) -> None:
        task = self._loops.pop(id(asyncio.get_running_loop()), None)
        tasks = [t for t in [task, *self._running.values()] if t]
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _loop(self) -> None:
        while True:
            for b in buildings.all_buildings(include_archived=False):
                with buildings.use(b):  # sync tasks started here belong to that building
                    try:
                        self.tick()
                    except Exception:
                        log.exception("Sync tick failed in building %s", b.slug)
            await asyncio.sleep(TICK_SECONDS)

    def tick(self, now: datetime | None = None) -> list[str]:
        now = now or datetime.now(UTC)
        with SessionLocal() as db:
            due = [
                s.id
                for s in db.scalars(
                    select(KBSource).where(KBSource.enabled.is_(True), KBSource.next_sync_at.is_not(None))
                )
                if _utc(s.next_sync_at) <= now
            ]
        return [sid for sid in due if self.start(sid)]


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


sync_manager = SyncManager()
