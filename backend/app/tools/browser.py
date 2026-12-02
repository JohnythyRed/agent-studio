"""A real browser for agents (Playwright, headless Chromium).

Each run + agent gets its own browser context (cookies, tabs) that is closed when the run ends.
Every request the page makes – including scripts, images and redirects – is checked: this machine
and private networks are blocked, so a page cannot be used to reach local services. Pages are
described to the model as readable text plus a numbered list of interactive elements; click and
type refer to those numbers.
"""

import asyncio
import ipaddress
import logging
import socket
import time
from typing import Any
from urllib.parse import urlparse

from .. import webpolicy
from ..config import get_settings
from ..plugins import register_tool
from .base import Tool, ToolContext, ToolError, safe_path, truncate

log = logging.getLogger(__name__)

IDLE_SECONDS = 600
MAX_SESSIONS = 6
NAV_TIMEOUT_MS = 30_000
ACTION_TIMEOUT_MS = 10_000
TEXT_LIMIT = 12_000
MAX_ELEMENTS = 120

# Marks visible interactive elements with data-as-ref and returns their description.
SNAPSHOT_JS = """
(max) => {
  document.querySelectorAll('[data-as-ref]').forEach(e => e.removeAttribute('data-as-ref'));
  const sel = 'a[href], button, input:not([type=hidden]), select, textarea, summary, [role=button], ' +
              '[role=link], [role=tab], [role=menuitem], [role=checkbox], [contenteditable=true]';
  const out = [];
  let n = 0;
  for (const el of document.querySelectorAll(sel)) {
    const r = el.getBoundingClientRect();
    const style = getComputedStyle(el);
    if (r.width < 2 || r.height < 2 || style.visibility === 'hidden' || style.display === 'none') continue;
    if (el.disabled) continue;
    n += 1;
    el.setAttribute('data-as-ref', String(n));
    const tag = el.tagName.toLowerCase();
    const type = el.getAttribute('type') || '';
    const role = el.getAttribute('role') || (tag === 'a' ? 'link' : tag === 'select' ? 'select' :
      tag === 'textarea' || (tag === 'input' && !['button','submit','checkbox','radio','reset'].includes(type))
        ? 'textbox' : tag === 'input' ? type : tag);
    let name = (el.getAttribute('aria-label') || el.innerText || el.value || el.getAttribute('placeholder') ||
      el.getAttribute('title') || el.getAttribute('name') || '').trim().replace(/\\s+/g, ' ').slice(0, 80);
    let extra = '';
    if (role === 'textbox' && el.value) extra = ` = "${String(el.value).slice(0, 40)}"`;
    if (tag === 'select') extra = ` = "${el.options[el.selectedIndex]?.text ?? ''}"`;
    if (type === 'checkbox' || type === 'radio') extra = el.checked ? ' [checked]' : '';
    if (tag === 'a') extra += ` -> ${el.getAttribute('href').slice(0, 80)}`;
    out.push(`[${n}] ${role} "${name}"${extra}`);
    if (n >= max) break;
  }
  return out;
}
"""

TEXT_JS = """
() => {
  const clone = document.body ? document.body.cloneNode(true) : null;
  if (!clone) return '';
  clone.querySelectorAll('script, style, noscript, svg, template').forEach(e => e.remove());
  return clone.innerText.split('\\n').map(l => l.trim()).filter(Boolean).join('\\n');
}
"""


def _blocked_host(host: str, cache: dict[str, bool]) -> bool:
    if host in cache:
        return cache[host]
    try:
        infos = socket.getaddrinfo(host, None)
        blocked = any(
            (ip := ipaddress.ip_address(i[4][0])).is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
            for i in infos
        )
    except (OSError, ValueError):
        blocked = True
    cache[host] = blocked
    return blocked


class BrowserSession:
    def __init__(self, context, page) -> None:
        self.context = context
        self.page = page
        self.used = time.monotonic()
        self.shots = 0
        self.lock = asyncio.Lock()


class BrowserManager:
    """One shared Chromium process; a context per (run, agent)."""

    def __init__(self) -> None:
        self._pw = None
        self._browser = None
        self._sessions: dict[tuple[str, str], BrowserSession] = {}
        self._lock = asyncio.Lock()
        self.allow_private = False  # tests point the browser at a local server

    async def _ensure_browser(self):
        if self._browser is not None and self._browser.is_connected():
            return self._browser
        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:
            raise ToolError("The browser is not installed (playwright install chromium)") from exc
        if self._pw is None:
            self._pw = await async_playwright().start()
        path = get_settings().browser_path
        try:
            self._browser = await self._pw.chromium.launch(
                headless=True, executable_path=str(path) if path else None, args=["--disable-dev-shm-usage"]
            )
        except Exception as exc:
            raise ToolError(f"Cannot start the browser: {exc}") from exc
        return self._browser

    async def session(self, run_id: str, agent_id: str) -> BrowserSession:
        async with self._lock:
            await self._close_idle()
            key = (run_id, agent_id)
            if key in self._sessions:
                return self._sessions[key]
            if len(self._sessions) >= MAX_SESSIONS:
                raise ToolError("Too many browsers are open right now – try again later")
            browser = await self._ensure_browser()
            context = await browser.new_context(
                accept_downloads=False,
                viewport={"width": 1280, "height": 900},
                locale="cs-CZ",
            )
            context.set_default_timeout(ACTION_TIMEOUT_MS)
            context.set_default_navigation_timeout(NAV_TIMEOUT_MS)
            cache: dict[str, bool] = {}

            async def guard(route):
                url = urlparse(route.request.url)
                if url.scheme in ("data", "blob", "about"):
                    return await route.continue_()
                host = url.hostname or ""
                if url.scheme not in ("http", "https", "ws", "wss") or (
                    not self.allow_private and await asyncio.to_thread(_blocked_host, host, cache)
                ):
                    return await route.abort("blockedbyclient")
                await route.continue_()

            await context.route("**/*", guard)
            page = await context.new_page()
            session = BrowserSession(context, page)
            self._sessions[key] = session
            return session

    async def _close_idle(self) -> None:
        now = time.monotonic()
        for key, s in list(self._sessions.items()):
            if now - s.used > IDLE_SECONDS:
                await self._close(key)

    async def _close(self, key: tuple[str, str]) -> None:
        s = self._sessions.pop(key, None)
        if s is not None:
            try:
                await s.context.close()
            except Exception:
                pass

    async def close_run(self, run_id: str) -> None:
        for key in [k for k in self._sessions if k[0] == run_id]:
            await self._close(key)

    async def shutdown(self) -> None:
        for key in list(self._sessions):
            await self._close(key)
        if self._browser is not None:
            try:
                await self._browser.close()
            except Exception:
                pass
        if self._pw is not None:
            await self._pw.stop()
        self._browser = self._pw = None


browser_manager = BrowserManager()


async def describe(page, with_text: bool = True) -> str:
    """Title, URL, readable text and the numbered interactive elements of the page."""
    try:
        await page.wait_for_load_state("domcontentloaded", timeout=5000)
    except Exception:
        pass
    elements = await page.evaluate(SNAPSHOT_JS, MAX_ELEMENTS)
    parts = [f"# {await page.title()}", page.url]
    if with_text:
        parts.append(truncate(await page.evaluate(TEXT_JS), TEXT_LIMIT))
    parts.append("Interactive elements (use the number with browser_click / browser_type):")
    parts.append("\n".join(elements) or "(none)")
    return "\n\n".join(parts)


async def _locator(page, ref: Any):
    try:
        n = int(ref)
    except (TypeError, ValueError) as exc:
        raise ToolError("'ref' is the number of an element from the last page description") from exc
    loc = page.locator(f'[data-as-ref="{n}"]').first
    if not await loc.count():
        raise ToolError(f"There is no element [{n}] – use the numbers from the latest page description")
    return loc


async def _with_page(ctx: ToolContext, fn):
    session = await browser_manager.session(ctx.run_id, ctx.agent_id)
    async with session.lock:
        session.used = time.monotonic()
        try:
            return await fn(session)
        except ToolError:
            raise
        except Exception as exc:
            text = str(exc).split("\n")[0]
            if "blockedbyclient" in text.lower() or "ERR_BLOCKED_BY_CLIENT" in text or "chrome-error://" in text:
                raise ToolError("Local and private network addresses are blocked") from exc
            raise ToolError(f"Browser: {text}") from exc


@register_tool
class BrowserOpen(Tool):
    name = "browser_open"
    description = (
        "Open a web page in a real browser (runs JavaScript, keeps cookies for this task). Returns the page "
        "text and a numbered list of links, buttons and form fields. Use url 'back' to go back. Honours "
        "robots.txt and waits a few seconds between pages of one site. Never log in or get around a paywall."
    )
    label = {"cs": "Prohlížeč: otevřít stránku", "en": "Browser: open page"}
    parameters = {
        "type": "object",
        "properties": {"url": {"type": "string", "description": "http(s) URL, or 'back' / 'reload'"}},
        "required": ["url"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        url = str(args.get("url") or "").strip()

        async def go(s: BrowserSession) -> str:
            if url == "back":
                await s.page.go_back()
            elif url == "reload":
                await s.page.reload()
            else:
                parsed = urlparse(url)
                if parsed.scheme not in ("http", "https") or not parsed.hostname:
                    raise ToolError("Only http(s) URLs are allowed")
                if not browser_manager.allow_private and await asyncio.to_thread(_blocked_host, parsed.hostname, {}):
                    raise ToolError("Local and private network addresses are blocked")
                if not browser_manager.allow_private:  # tests serve pages locally without robots.txt
                    try:
                        await webpolicy.polite(url)
                    except webpolicy.Disallowed as exc:
                        raise ToolError(str(exc)) from exc
                resp = await s.page.goto(url, wait_until="domcontentloaded")
                if resp is not None and resp.status >= 400:
                    return f"HTTP {resp.status}\n\n" + await describe(s.page)
            return await describe(s.page)

        return await _with_page(ctx, go)


@register_tool
class BrowserClick(Tool):
    name = "browser_click"
    description = "Click an element of the current page by its number from the page description."
    label = {"cs": "Prohlížeč: kliknout", "en": "Browser: click"}
    requires_approval_default = True
    parameters = {
        "type": "object",
        "properties": {"ref": {"type": "integer", "description": "Element number"}},
        "required": ["ref"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        async def click(s: BrowserSession) -> str:
            await (await _locator(s.page, args.get("ref"))).click()
            try:
                await s.page.wait_for_load_state("domcontentloaded", timeout=5000)
            except Exception:
                pass
            await asyncio.sleep(0.3)  # let scripts react
            return await describe(s.page)

        return await _with_page(ctx, click)


@register_tool
class BrowserType(Tool):
    name = "browser_type"
    description = (
        "Fill a text field (or choose an option of a select) on the current page by its number. "
        "Set submit to press Enter afterwards."
    )
    label = {"cs": "Prohlížeč: vyplnit pole", "en": "Browser: type"}
    requires_approval_default = True
    parameters = {
        "type": "object",
        "properties": {
            "ref": {"type": "integer"},
            "text": {"type": "string"},
            "submit": {"type": "boolean"},
        },
        "required": ["ref", "text"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        async def fill(s: BrowserSession) -> str:
            el = await _locator(s.page, args.get("ref"))
            text = str(args.get("text", ""))
            if await el.evaluate("e => e.tagName.toLowerCase()") == "select":
                await el.select_option(label=text)
            else:
                await el.fill(text)
            if args.get("submit"):
                await el.press("Enter")
                try:
                    await s.page.wait_for_load_state("domcontentloaded", timeout=5000)
                except Exception:
                    pass
                await asyncio.sleep(0.3)
            return await describe(s.page)

        return await _with_page(ctx, fill)


@register_tool
class BrowserRead(Tool):
    name = "browser_read"
    description = (
        "Read the current page again: its full text from a given character offset (for long pages), "
        "or the text of elements matching a CSS selector."
    )
    label = {"cs": "Prohlížeč: číst stránku", "en": "Browser: read page"}
    parameters = {
        "type": "object",
        "properties": {
            "offset": {"type": "integer", "minimum": 0},
            "selector": {"type": "string", "description": "Optional CSS selector"},
        },
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        async def read(s: BrowserSession) -> str:
            if args.get("selector"):
                texts = await s.page.locator(str(args["selector"])).all_inner_texts()
                return truncate("\n---\n".join(t.strip() for t in texts[:50]) or "(no match)", TEXT_LIMIT)
            text = await s.page.evaluate(TEXT_JS)
            offset = int(args.get("offset") or 0)
            part = text[offset : offset + TEXT_LIMIT]
            more = len(text) - offset - len(part)
            tail = f"\n\n[… {more} more characters, continue with offset {offset + len(part)}]" if more > 0 else ""
            return f"{s.page.url}\n\n{part}{tail}"

        return await _with_page(ctx, read)


@register_tool
class BrowserScreenshot(Tool):
    name = "browser_screenshot"
    description = "Save a screenshot of the current page into the workspace (PNG) and return its path."
    label = {"cs": "Prohlížeč: snímek obrazovky", "en": "Browser: screenshot"}
    parameters = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Target file, default browser/shot-N.png"},
            "full_page": {"type": "boolean"},
        },
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        async def shot(s: BrowserSession) -> str:
            s.shots += 1
            rel = str(args.get("path") or f"browser/shot-{s.shots}.png")
            if not rel.lower().endswith(".png"):
                rel += ".png"
            target = safe_path(ctx.workspace, rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            await s.page.screenshot(path=str(target), full_page=bool(args.get("full_page")))
            return f"Saved {rel} ({s.page.url})"

        return await _with_page(ctx, shot)
