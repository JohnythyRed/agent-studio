"""Web search (private SearXNG when configured, else DuckDuckGo) and page fetching.

fetch_url honours robots.txt, waits between requests to one site and caches pages (webpolicy.py).
"""

import asyncio
import ipaddress
import socket
from typing import Any
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup

from .. import webpolicy
from ..config import get_settings
from ..plugins import register_tool
from .base import Tool, ToolContext, ToolError, truncate

_MAX_BYTES = 3_000_000


@register_tool
class WebSearch(Tool):
    name = "web_search"
    description = (
        "Search the web. Returns titles, URLs, snippets and dates of the top results. Cite the URLs you use; "
        "read a page with fetch_url before relying on details that are not in the snippet."
    )
    label = {"cs": "Vyhledávání na webu", "en": "Web search"}
    parameters = {
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "max_results": {"type": "integer", "minimum": 1, "maximum": 20},
            "language": {"type": "string", "description": "e.g. cs-CZ (default) or en-US"},
            "time_range": {"type": "string", "enum": ["", "day", "week", "month", "year"]},
        },
        "required": ["query"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        limit = int(args.get("max_results") or 5)
        base = get_settings().searxng_url.rstrip("/")
        if base:
            try:
                return await _searxng(base, args, limit)
            except (httpx.HTTPError, ValueError, KeyError):
                pass  # fall back to DuckDuckGo
        from ddgs import DDGS

        try:
            results = await asyncio.to_thread(lambda: DDGS().text(args["query"], max_results=limit))
        except Exception as exc:
            raise ToolError(f"Search failed: {exc}") from exc
        if not results:
            return "No results."
        return "\n\n".join(
            f"{i}. {r.get('title', '')}\n{r.get('href', '')}\n{r.get('body', '')}" for i, r in enumerate(results, 1)
        )


async def _searxng(base: str, args: dict[str, Any], limit: int) -> str:
    params = {"q": args["query"], "format": "json", "language": args.get("language") or "cs-CZ"}
    if args.get("time_range"):
        params["time_range"] = args["time_range"]
    async with httpx.AsyncClient(transport=webpolicy.TRANSPORT, timeout=25) as client:
        resp = await client.get(base + "/search", params=params)
        resp.raise_for_status()
        results = resp.json()["results"][:limit]
    if not results:
        return "No results."
    out = []
    for i, r in enumerate(results, 1):
        date = f" ({str(r['publishedDate'])[:10]})" if r.get("publishedDate") else ""
        out.append(f"{i}. {r.get('title', '')}{date}\n{r.get('url', '')}\n{r.get('content', '')}")
    return "\n\n".join(out)


def _check_public(url: str) -> None:
    """Refuse URLs that point to this machine or the local network."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ToolError("Only http(s) URLs are allowed")
    try:
        infos = socket.getaddrinfo(parsed.hostname, None)
    except socket.gaierror as exc:
        raise ToolError(f"Cannot resolve {parsed.hostname}") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            raise ToolError("Local and private network addresses are blocked")


@register_tool
class FetchUrl(Tool):
    name = "fetch_url"
    description = (
        "Download a web page and return its readable text. Honours robots.txt (a disallowed page must not be used) "
        "and waits a few seconds between requests to one site; pages are cached for a few hours."
    )
    label = {"cs": "Načtení stránky", "en": "Fetch page"}
    parameters = {
        "type": "object",
        "properties": {"url": {"type": "string"}},
        "required": ["url"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        url = args["url"]
        hit = webpolicy.cached(url)
        if hit is not None:
            return hit
        first = url
        await asyncio.to_thread(_check_public, url)
        try:
            async with httpx.AsyncClient(
                transport=webpolicy.TRANSPORT,
                follow_redirects=False,
                timeout=20,
                headers={"User-Agent": webpolicy.USER_AGENT},
            ) as client:
                for _ in range(5):  # follow redirects manually so each hop is checked
                    await webpolicy.polite(url)
                    resp = await client.get(url)
                    if resp.is_redirect and "location" in resp.headers:
                        url = str(resp.url.join(resp.headers["location"]))
                        await asyncio.to_thread(_check_public, url)
                        continue
                    break
        except webpolicy.Disallowed as exc:
            raise ToolError(str(exc)) from exc
        except httpx.HTTPError as exc:
            raise ToolError(f"Request failed: {exc}") from exc
        text = _readable(resp, url)
        webpolicy.remember(first, text)
        return text


def _readable(resp: httpx.Response, url: str) -> str:
    if resp.status_code >= 400:
        raise ToolError(f"HTTP {resp.status_code}")
    body = resp.content[:_MAX_BYTES]
    ctype = resp.headers.get("content-type", "")
    if "html" in ctype:
        soup = BeautifulSoup(body, "html.parser")
        for tag in soup(["script", "style", "noscript", "svg"]):
            tag.decompose()
        title = soup.title.get_text(strip=True) if soup.title else ""
        text = "\n".join(line for line in soup.get_text("\n").splitlines() if line.strip())
        return truncate(f"# {title}\n{url}\n\n{text}")
    if ctype.startswith("text/") or "json" in ctype or "xml" in ctype:
        return truncate(body.decode(resp.encoding or "utf-8", errors="replace"))
    raise ToolError(f"Unsupported content type: {ctype}")
