"""Polite web access for agents: robots.txt, a minimum interval per site and a small page cache.

Used by `fetch_url` and `browser_open` (top-level navigation only; a page's own scripts and images are not
counted). Rules:
- robots.txt is read once per host (cached for an hour) and honoured for the user agent token `AgentStudioBot`.
  Missing robots.txt (4xx) = everything allowed; a server error or timeout = nothing allowed for now (RFC 9309).
- At most one request per host every `MIN_INTERVAL` seconds (or the site's Crawl-delay when it is longer).
- Fetched pages are cached for `CACHE_TTL` seconds, so several agents of a run reading the same page cost one request.
Tests replace `TRANSPORT` (an httpx transport) and may set `MIN_INTERVAL = 0`.
"""

import asyncio
import time
import urllib.robotparser
from collections import OrderedDict
from typing import Any
from urllib.parse import urlparse

import httpx

BOT_TOKEN = "AgentStudioBot"
USER_AGENT = f"Mozilla/5.0 (compatible; {BOT_TOKEN}/1.0; respects robots.txt)"
MIN_INTERVAL = 3.0  # seconds between two requests to one host
ROBOTS_TTL = 3600.0
CACHE_TTL = 6 * 3600.0
CACHE_SIZE = 300
TRANSPORT: httpx.AsyncBaseTransport | None = None

_robots: dict[str, tuple[float, urllib.robotparser.RobotFileParser | None, bool]] = {}
_last: dict[str, float] = {}
_locks: dict[str, asyncio.Lock] = {}
_cache: "OrderedDict[str, tuple[float, Any]]" = OrderedDict()


class Disallowed(Exception):
    """robots.txt of the site does not allow this URL."""


def _origin(url: str) -> str:
    p = urlparse(url)
    return f"{p.scheme}://{p.netloc}".lower()


async def _load_robots(origin: str) -> tuple[urllib.robotparser.RobotFileParser | None, bool]:
    """(parser or None, allow_all). None + False = the site is unreachable: disallow for now."""
    try:
        async with httpx.AsyncClient(
            transport=TRANSPORT, timeout=10, follow_redirects=True, headers={"User-Agent": USER_AGENT}
        ) as client:
            resp = await client.get(origin + "/robots.txt")
    except httpx.HTTPError:
        return None, False
    if 400 <= resp.status_code < 500:
        return None, True
    if resp.status_code >= 500:
        return None, False
    parser = urllib.robotparser.RobotFileParser()
    parser.parse(resp.text.splitlines())
    return parser, False


async def _robots_for(origin: str) -> tuple[urllib.robotparser.RobotFileParser | None, bool]:
    now = time.monotonic()
    hit = _robots.get(origin)
    if hit and now - hit[0] < ROBOTS_TTL:
        return hit[1], hit[2]
    parser, allow_all = await _load_robots(origin)
    # An unreachable site is retried sooner than an hour.
    _robots[origin] = (now if (parser or allow_all) else now - ROBOTS_TTL + 300, parser, allow_all)
    return parser, allow_all


async def check(url: str) -> float:
    """Raises Disallowed when robots.txt forbids the URL; returns the site's crawl delay (seconds)."""
    origin = _origin(url)
    parser, allow_all = await _robots_for(origin)
    if allow_all:
        return MIN_INTERVAL
    if parser is None:
        raise Disallowed(f"{origin} does not answer (robots.txt unavailable) – try again later")
    if not parser.can_fetch(BOT_TOKEN, url):
        raise Disallowed(f"robots.txt of {origin} does not allow {url} – do not use this page")
    delay = parser.crawl_delay(BOT_TOKEN)
    return max(MIN_INTERVAL, float(delay or 0))


async def wait_turn(url: str, interval: float) -> None:
    """Waits until this host may get the next request."""
    host = urlparse(url).netloc.lower()
    lock = _locks.setdefault(host, asyncio.Lock())
    async with lock:
        wait = _last.get(host, 0.0) + interval - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)
        _last[host] = time.monotonic()


async def polite(url: str) -> None:
    """robots.txt check + rate limit for one request; raises Disallowed."""
    interval = await check(url)
    await wait_turn(url, interval)


def cached(url: str) -> Any | None:
    hit = _cache.get(url)
    if hit and time.monotonic() - hit[0] < CACHE_TTL:
        _cache.move_to_end(url)
        return hit[1]
    return None


def remember(url: str, value: Any) -> None:
    _cache[url] = (time.monotonic(), value)
    _cache.move_to_end(url)
    while len(_cache) > CACHE_SIZE:
        _cache.popitem(last=False)


def reset() -> None:
    """Forget everything (tests)."""
    _robots.clear()
    _last.clear()
    _locks.clear()
    _cache.clear()
