"""Web atlas: what the explorer learned about websites, the scripts built from it, and running them.

- Structured knowledge (sites, pages, elements, tasks, script versions, runs) lives in the building database.
- Page snapshots (accessibility tree) and screenshots live as files in <data_dir>/web-atlas/ (30 days, the latest
  snapshot of every page is kept); the active script of every task is also written there as a file, which the
  stack's git service commits to the `web-skripty` repository.
- Scripts run in the shared browser (stack service "browser") through its runner – no AI model is needed for that.
- A failing scheduled script starts the room's repair run (an agent conversation); a script that needs a person
  (login, CAPTCHA, payment, order) posts the noVNC link to the room's chat channel.
"""

import base64
import difflib
import hashlib
import json
import logging
import re
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .db import SessionLocal
from .models import (
    AtlasElement,
    AtlasPage,
    AtlasRun,
    AtlasScriptVersion,
    AtlasSite,
    AtlasTask,
    Channel,
    Conversation,
    Room,
)

log = logging.getLogger(__name__)

KEY_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,78}$")
SENSITIVE = {"", "login", "captcha", "payment", "order"}
FILE_DAYS = 30
TRANSPORT: httpx.AsyncBaseTransport | None = None  # tests


class AtlasError(Exception):
    """A Czech message for the agent / user."""


# --- helpers -------------------------------------------------------------------------------------------------
def root() -> Path:
    d = get_settings().data_dir / "web-atlas"
    d.mkdir(parents=True, exist_ok=True)
    return d


def domain_of(value: str) -> str:
    v = (value or "").strip().lower()
    host = urlparse(v if "://" in v else f"https://{v}").hostname or ""
    host = host.removeprefix("www.")
    if not host or "." not in host:
        raise AtlasError(f"„{value}“ není platná doména webu (např. obchod.example).")
    return host


def check_key(key: str, what: str = "klíč") -> str:
    key = (key or "").strip().lower()
    if not KEY_RE.match(key):
        raise AtlasError(f"Neplatný {what} „{key}“: jen malá písmena bez diakritiky, číslice a pomlčky.")
    return key


def site(db: Session, domain: str, create: bool = False) -> AtlasSite | None:
    d = domain_of(domain)
    s = db.scalar(select(AtlasSite).where(AtlasSite.domain == d))
    if s is None and create:
        s = AtlasSite(domain=d, name=d)
        db.add(s)
        db.flush()
    return s


def task(db: Session, key: str) -> AtlasTask:
    t = db.scalar(select(AtlasTask).where(AtlasTask.key == (key or "").strip().lower()))
    if t is None:
        raise AtlasError(f"Úkol „{key}“ neexistuje. Seznam úkolů ukáže atlas_site bez domény.")
    return t


def _write(rel: str, data: bytes) -> str:
    p = root() / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return rel


def read_text(rel: str) -> str:
    if not rel:
        return ""
    p = (root() / rel).resolve()
    if root().resolve() not in p.parents or not p.exists():
        return ""
    return p.read_text(errors="replace")


def _stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%d-%H%M%S")


def save_evidence(prefix: str, ev: dict) -> tuple[str, str]:
    """Store a snapshot (text) and a screenshot (jpeg) from the runner; returns their relative paths."""
    snap = shot = ""
    if ev.get("snapshot"):
        snap = _write(f"{prefix}-{_stamp()}.yaml", ev["snapshot"].encode())
    if ev.get("screenshot_b64"):
        try:
            shot = _write(f"{prefix}-{_stamp()}.jpg", base64.b64decode(ev["screenshot_b64"]))
        except ValueError:
            shot = ""
    return snap, shot


def snapshot_diff(old: str, new: str, limit: int = 4000) -> str:
    """What changed on the page (unified diff of the accessibility trees), shortened."""
    if not old or not new:
        return ""
    lines = list(difflib.unified_diff(old.splitlines(), new.splitlines(), "dříve", "teď", n=1, lineterm=""))
    text = "\n".join(lines)
    return text if len(text) <= limit else text[:limit] + "\n… (zkráceno)"


# --- runner (shared browser) -----------------------------------------------------------------------------------
async def runner(path: str, body: dict, timeout: float = 60) -> dict:
    s = get_settings()
    if not s.browser_runner_url:
        raise AtlasError("Sdílený prohlížeč není nastavený (AGENT_STUDIO_BROWSER_RUNNER_URL).")
    async with httpx.AsyncClient(timeout=timeout + 15, transport=TRANSPORT) as c:
        try:
            r = await c.post(
                s.browser_runner_url.rstrip("/") + path, json=body, headers={"x-runner-token": s.browser_runner_token}
            )
        except httpx.HTTPError as exc:
            raise AtlasError(f"Sdílený prohlížeč neodpovídá ({type(exc).__name__}).") from exc
    if r.status_code != 200:
        raise AtlasError(f"Sdílený prohlížeč vrátil chybu {r.status_code}: {r.text[:300]}")
    data = r.json()
    if data.get("error") and path != "/run":
        raise AtlasError(str(data["error"]))
    return data


# --- knowledge -----------------------------------------------------------------------------------------------
def describe_site(db: Session, domain: str) -> str:
    s = site(db, domain)
    if s is None:
        return f"Web {domain_of(domain)} v atlasu ještě není – je potřeba ho prozkoumat."
    out = [f"# {s.domain}" + (" (vyžaduje přihlášení)" if s.needs_login else ""), s.notes or ""]
    pages = db.scalars(select(AtlasPage).where(AtlasPage.site_id == s.id).order_by(AtlasPage.key)).all()
    for p in pages:
        out.append(
            f"\n## stránka `{p.key}` ({p.page_type}) – {p.purpose}\nadresa: {p.url_pattern}  · prozkoumáno "
            f"{p.explored_at:%d. %m. %Y}"
        )
        for e in db.scalars(select(AtlasElement).where(AtlasElement.page_id == p.id).order_by(AtlasElement.key)):
            flag = f" ⚠️ CITLIVÉ ({e.sensitive}) – jen člověk" if e.sensitive else ""
            inside = f" (uvnitř `{e.within}`, lokátory relativně k němu)" if e.within else ""
            out.append(
                f"- `{e.key}`: {e.purpose}{inside}{flag}\n  lokátory: {json.dumps(e.locators, ensure_ascii=False)}"
            )
    tasks = db.scalars(select(AtlasTask).where(AtlasTask.site_id == s.id).order_by(AtlasTask.key)).all()
    if tasks:
        out.append("\n## úkoly")
        out += [f"- `{t.key}` [{t.status}, verze {t.active_version or '-'}]: {t.description}" for t in tasks]
    return "\n".join(x for x in out if x is not None)


def list_all(db: Session) -> str:
    sites = db.scalars(select(AtlasSite).order_by(AtlasSite.domain)).all()
    if not sites:
        return "Atlas je zatím prázdný."
    lines = []
    for s in sites:
        tasks = db.scalars(select(AtlasTask).where(AtlasTask.site_id == s.id)).all()
        lines.append(f"- {s.domain}: " + (", ".join(f"`{t.key}` [{t.status}]" for t in tasks) or "bez úkolů"))
    return "\n".join(lines)


async def capture_page(
    domain: str, key: str, page_type: str, url_pattern: str, purpose: str, url_contains: str = ""
) -> str:
    key = check_key(key, "klíč stránky")
    ev = await runner("/capture", {"url_contains": url_contains})
    d = domain_of(domain)
    if domain_of(ev.get("url") or d) != d:
        raise AtlasError(f"Otevřená stránka je {ev.get('url')}, ne {d}. Nejdřív na ni přejdi.")
    snap, shot = save_evidence(f"snapshots/{d}/{key}", ev)
    digest = hashlib.sha256((ev.get("snapshot") or "").encode()).hexdigest()
    with SessionLocal() as db:
        s = site(db, d, create=True)
        p = db.scalar(select(AtlasPage).where(AtlasPage.site_id == s.id, AtlasPage.key == key))
        old = read_text(p.snapshot_path) if p else ""
        if p is None:
            p = AtlasPage(site_id=s.id, key=key)
            db.add(p)
        p.page_type, p.url_pattern, p.purpose = page_type[:60], url_pattern[:1000], purpose
        p.title = (ev.get("title") or "")[:300]
        p.snapshot_path, p.screenshot_path, p.snapshot_hash = snap, shot, digest
        p.explored_at = datetime.now(UTC)
        db.commit()
    changed = "beze změny" if not old or hashlib.sha256(old.encode()).hexdigest() == digest else "stránka se změnila"
    return (
        f"Stránka `{key}` uložena ({ev.get('url')}, „{ev.get('title', '')}“, {changed}). "
        f"Snímek {len(ev.get('snapshot') or '')} znaků."
    )


async def save_elements(domain: str, page_key: str, elements: list[dict], url_contains: str = "") -> str:
    page_key = check_key(page_key, "klíč stránky")
    with SessionLocal() as db:
        s = site(db, domain)
        page = s and db.scalar(select(AtlasPage).where(AtlasPage.site_id == s.id, AtlasPage.key == page_key))
        if page is None:
            raise AtlasError(f"Stránka `{page_key}` není uložená – nejdřív atlas_capture_page.")
        stored = {e.key: e.locators for e in db.scalars(select(AtlasElement).where(AtlasElement.page_id == page.id))}
    # A child element (price inside a product card) is checked inside the first card: "<card> >> <child>".
    parents = {**stored, **{e.get("key", ""): e.get("locators") or [] for e in elements if not e.get("within")}}

    def full(e: dict, loc: str) -> str:
        within = (e.get("within") or "").strip()
        if not within:
            return str(loc)
        if not parents.get(within):
            raise AtlasError(f"Prvek `{e.get('key')}` je uvnitř `{within}`, ale ten nemá uložený lokátor.")
        return f"{parents[within][0]} >> nth=0 >> {loc}"

    locs = sorted({full(e, x) for e in elements for x in (e.get("locators") or [])})
    checked = await runner("/check", {"url_contains": url_contains, "locators": locs}) if locs else {"results": []}
    found = {r["locator"]: r for r in checked.get("results", [])}
    report = []
    with SessionLocal() as db:
        page = db.get(AtlasPage, page.id)
        for e in elements[:60]:
            key = check_key(e.get("key", ""), "klíč prvku")
            sensitive = (e.get("sensitive") or "").strip().lower()
            if sensitive not in SENSITIVE:
                raise AtlasError(f"sensitive musí být jedno z: {', '.join(sorted(SENSITIVE - {''}))} nebo prázdné.")
            good = [x for x in e.get("locators") or [] if (found.get(full(e, x)) or {}).get("count", 0) >= 1]
            bad = [x for x in e.get("locators") or [] if x not in good]
            row = db.scalar(select(AtlasElement).where(AtlasElement.page_id == page.id, AtlasElement.key == key))
            if not good:
                report.append(f"✗ `{key}`: žádný lokátor na stránce nic nenašel – neuloženo ({', '.join(bad)})")
                continue
            if row is None:
                row = AtlasElement(page_id=page.id, key=key)
                db.add(row)
            row.purpose, row.role, row.name = (
                e.get("purpose", ""),
                (e.get("role") or "")[:60],
                (e.get("name") or "")[:300],
            )
            row.locators, row.sensitive, row.verified_at = good, sensitive, datetime.now(UTC)
            row.within = (e.get("within") or "").strip()
            multi = [x for x in good if found[full(e, x)]["count"] > 1]
            report.append(
                f"✓ `{key}`: {len(good)} ověřených lokátorů"
                + (f", nefunkční vynechány: {', '.join(bad)}" if bad else "")
                + (f" (pozor, víc shod: {', '.join(multi)})" if multi else "")
            )
        db.commit()
    return "\n".join(report)


async def inspect(locator: str, url_contains: str = "", depth: int = 6) -> str:
    """Simplified HTML (useful attributes only) of the first element matching `locator` in the shared browser."""
    out = await runner("/inspect", {"url_contains": url_contains, "locator": locator, "depth": depth})
    if not out.get("count"):
        return f"Lokátor `{locator}` na stránce {out.get('url')} nic nenašel."
    return f"{out['count']}× na {out.get('url')}; první shoda:\n{out.get('html', '')}"


def save_task(
    db: Session,
    *,
    key: str,
    domain: str,
    description: str,
    params: dict,
    default_params: dict,
    steps: list,
    trigger: dict | None,
    room_id: str | None,
    user_id: str | None,
) -> AtlasTask:
    from .scheduler import ScheduleError, next_run, validate_trigger

    key = check_key(key, "klíč úkolu")
    s = site(db, domain, create=True)
    t = db.scalar(select(AtlasTask).where(AtlasTask.key == key))
    if t is None:
        t = AtlasTask(key=key, site_id=s.id, room_id=room_id, user_id=user_id)
        db.add(t)
    elif t.site_id != s.id:
        raise AtlasError(f"Úkol `{key}` už patří k jinému webu.")
    t.description, t.params, t.default_params, t.steps = description, params or {}, default_params or {}, steps or []
    t.room_id = t.room_id or room_id
    t.user_id = t.user_id or user_id
    if trigger:
        try:
            t.trigger = validate_trigger(trigger, t.timezone)
        except (ScheduleError, ValueError) as exc:
            raise AtlasError(f"Neplatný plán spouštění: {exc}") from exc
        t.next_run_at = next_run(t.trigger, t.timezone, datetime.now(UTC))
    elif trigger is not None:
        t.trigger, t.next_run_at = {}, None
    db.flush()
    return t


def save_script(db: Session, task_key: str, code: str, note: str, author: str) -> AtlasScriptVersion:
    t = task(db, task_key)
    if "export default" not in code:
        raise AtlasError(
            "Skript musí být ES modul s `export default async function ({ page, params, step, pick, human })`."
        )
    last = (
        db.scalar(
            select(AtlasScriptVersion.version)
            .where(AtlasScriptVersion.task_id == t.id)
            .order_by(AtlasScriptVersion.version.desc())
            .limit(1)
        )
        or 0
    )
    v = AtlasScriptVersion(task_id=t.id, version=last + 1, code=code, note=note, author=author)
    db.add(v)
    db.flush()
    domain = db.get(AtlasSite, t.site_id).domain
    _write(f"scripts/{domain}/{t.key}/v{v.version}.mjs", code.encode())
    return v


def version_row(db: Session, t: AtlasTask, version: int | None) -> AtlasScriptVersion:
    q = select(AtlasScriptVersion).where(AtlasScriptVersion.task_id == t.id)
    q = q.where(AtlasScriptVersion.version == version) if version else q.order_by(AtlasScriptVersion.version.desc())
    v = db.scalars(q.limit(1)).first()
    if v is None:
        raise AtlasError(f"Úkol `{t.key}` nemá skript" + (f" ve verzi {version}" if version else "") + ".")
    return v


def activate(db: Session, task_key: str, version: int) -> AtlasTask:
    t = task(db, task_key)
    v = version_row(db, t, version)
    if not v.test_ok:
        raise AtlasError(f"Verze {version} neprošla testem 3× po sobě (atlas_script_test) – nelze ji nasadit.")
    t.active_version, t.status, t.fail_streak = v.version, "active", 0
    domain = db.get(AtlasSite, t.site_id).domain
    _write(f"scripts/{domain}/{t.key}/active.mjs", v.code.encode())
    _write(
        f"scripts/{domain}/{t.key}/task.json",
        json.dumps(
            {
                "key": t.key,
                "description": t.description,
                "params": t.params,
                "default_params": t.default_params,
                "steps": t.steps,
                "trigger": t.trigger,
                "active_version": v.version,
            },
            ensure_ascii=False,
            indent=1,
        ).encode(),
    )
    return t


# --- running -------------------------------------------------------------------------------------------------
async def execute(
    task_key: str, trigger: str, params: dict | None = None, version: int | None = None, timeout_s: int = 180
) -> AtlasRun:
    """Run a script version (default: the active one) in the shared browser and record the run."""
    with SessionLocal() as db:
        t = task(db, task_key)
        v = version_row(db, t, version or t.active_version)
        domain = db.get(AtlasSite, t.site_id).domain
        task_id, code, ver = t.id, v.code, v.version
        merged = {**(t.default_params or {}), **(params or {})}
    started = time.monotonic()
    try:
        out = await runner("/run", {"code": code, "params": merged, "timeout_s": timeout_s}, timeout=timeout_s)
    except AtlasError as exc:
        out = {"status": "error", "error": str(exc)}
    snap = shot = ""
    if out.get("status") != "ok":
        snap, shot = save_evidence(f"runs/{domain}/{task_key}", out)
    with SessionLocal() as db:
        run = AtlasRun(
            task_id=task_id,
            version=ver,
            trigger=trigger,
            status=out.get("status", "error"),
            params=merged,
            result=out.get("result"),
            error=(out.get("error") or (out.get("human") or {}).get("message") or "")[:5000],
            step=(out.get("step") or "")[:300],
            url=(out.get("url") or "")[:1000],
            snapshot_path=snap,
            screenshot_path=shot,
            logs=(out.get("logs") or [])[-80:],
            duration_ms=int(out.get("duration_ms") or (time.monotonic() - started) * 1000),
        )
        if out.get("human"):
            run.result = {"human": out["human"]}
        db.add(run)
        t = db.get(AtlasTask, task_id)
        if trigger == "test":
            sv = version_row(db, t, ver)
            sv.test_ok = run.status in ("ok", "needs_human")
        elif version is None:  # a real run of the active version
            if run.status == "ok":
                t.fail_streak, t.status = 0, "active"
            elif run.status == "needs_human":
                t.status = "needs_human"
            else:
                t.fail_streak += 1
                t.status = "broken"
        db.commit()
        db.refresh(run)
        db.expunge(run)
    return run


def _row(item: dict) -> str:
    """One result row for the chat: the first field in bold, links as <url> (no Discord preview)."""
    parts, link = [], ""
    for value in item.values():
        text = " ".join(str(value).split())
        if not text:
            continue
        if text.startswith("http"):
            link = link or text
        else:
            parts.append(f"**{text}**" if not parts else text)
    return "• " + " · ".join(parts)[:300] + (f" <{link}>" if link else "")


def format_result(task_key: str, description: str, run: AtlasRun) -> str:
    view = get_settings().browser_view_url
    if run.status == "ok":
        r = run.result
        if isinstance(r, dict) and isinstance(r.get("message"), str):
            body = r["message"]
            rows = r.get("data")
            if isinstance(rows, list) and rows and all(isinstance(x, dict) for x in rows):
                body += "\n" + "\n".join(_row(x) for x in rows[:15])
        else:
            body = "```json\n" + json.dumps(r, ensure_ascii=False, indent=1)[:1500] + "\n```"
        return f"✅ **{description or task_key}**\n{body}"
    if run.status == "needs_human":
        human = (run.result or {}).get("human", {})
        return (
            f"🙋 **{description or task_key}** – potřebuju tě ({human.get('kind', '?')}): {human.get('message', '')}\n"
            f"Otevři prohlížeč: {view}\nAž budeš hotový, napiš sem „hotovo {task_key}“."
        )
    return f"❌ **{description or task_key}** selhal v kroku „{run.step}“: {run.error[:300]}"


async def post_to_room(room_id: str | None, text: str) -> bool:
    if not room_id:
        return False
    from .channels.base import ChannelError
    from .channels.service import adapter_for

    with SessionLocal() as db:
        channels = list(db.scalars(select(Channel).where(Channel.room_id == room_id, Channel.enabled.is_(True))))
        for c in channels:
            db.expunge(c)
    ok = False
    for c in channels:
        try:
            await adapter_for(c).post_to_channel(text)
            ok = True
        except ChannelError as exc:
            log.warning("atlas: posting to %s failed: %s", c.name, exc)
    return ok


def repair_prompt(t: AtlasTask, run: AtlasRun) -> str:
    return (
        f"Skript úkolu `{t.key}` ({t.description}) přestal fungovat.\n"
        f"Selhal v kroku „{run.step}“ s chybou: {run.error[:800]}\n"
        f"Oprav ho: zjisti příčinu (atlas_failure), prozkoumej znovu jen dotčenou stránku, aktualizuj prvky v atlasu, "
        f"ulož novou verzi skriptu, otestuj ji a když projde, nasaď ji. Pak stručně napiš, co se na webu změnilo "
        f"a co jsi upravil."
    )


async def start_repair(task_key: str, run: AtlasRun) -> str | None:
    from .engine.runner import manager

    with SessionLocal() as db:
        t = task(db, task_key)
        if not t.room_id or t.status == "repairing":
            return None
        room = db.get(Room, t.room_id)
        if room is None:
            return None
        conv = Conversation(
            room_id=room.id, title=f"🔧 Oprava {t.key} · {datetime.now():%d. %m. %H:%M}"[:80], user_id=t.user_id
        )
        db.add(conv)
        t.status = "repairing"
        db.commit()
        conv_id, prompt, user_id = conv.id, repair_prompt(t, run), t.user_id
    try:
        return await manager.start(
            conv_id, prompt, trigger={"kind": "atlas", "name": f"oprava {task_key}"}, user_id=user_id
        )
    except RuntimeError:
        with SessionLocal() as db:
            task(db, task_key).status = "broken"
            db.commit()
        return None


RETRY_DELAY_S = 20


async def run_and_report(task_key: str, trigger: str, params: dict | None = None) -> AtlasRun:
    """Run the active script and post the result. A scheduled run that fails is retried once (the web may just
    have hiccuped); failing twice in a row starts the repair room."""
    import asyncio

    run = await execute(task_key, trigger, params)
    if run.status in ("failed", "error") and trigger == "schedule":
        await asyncio.sleep(RETRY_DELAY_S)
        run = await execute(task_key, trigger, params)
    with SessionLocal() as db:
        t = task(db, task_key)
        room_id, desc, streak = t.room_id, t.description, t.fail_streak
    await post_to_room(room_id, format_result(task_key, desc, run))
    if run.status in ("failed", "error") and trigger == "schedule" and streak >= 2:
        if await start_repair(task_key, run):
            await post_to_room(room_id, f"🔧 Skript `{task_key}` selhal dvakrát po sobě – spouštím opraváře.")
    return run


async def run_finished(run_id: str) -> None:
    """RunManager hook: a repair run that ended without deploying a working version leaves the task broken."""
    from .models import Run

    with SessionLocal() as db:
        run = db.get(Run, run_id)
        trig = (run.trigger or {}) if run else {}
        if trig.get("kind") != "atlas" or not str(trig.get("name", "")).startswith("oprava "):
            return
        t = db.scalar(select(AtlasTask).where(AtlasTask.key == trig["name"].removeprefix("oprava ")))
        if t is None or t.status != "repairing":
            return
        t.status = "broken"
        db.commit()
        room_id, key = t.room_id, t.key
    await post_to_room(room_id, f"⚠️ Opravář skript `{key}` neopravil – podívej se prosím do konverzace opravy.")


async def tick(now: datetime | None = None) -> list[str]:
    """Scheduler hook (every 30 s per building): run due tasks; hourly file clean-up."""
    from .scheduler import next_run

    if not get_settings().browser_runner_url:
        return []
    now = now or datetime.now(UTC)
    with SessionLocal() as db:
        due = [
            t.key
            for t in db.scalars(
                select(AtlasTask).where(
                    AtlasTask.enabled.is_(True),
                    AtlasTask.next_run_at.is_not(None),
                    AtlasTask.active_version.is_not(None),
                )
            )
            if t.next_run_at.replace(tzinfo=t.next_run_at.tzinfo or UTC) <= now and t.status != "repairing"
        ]
        for key in due:
            t = task(db, key)
            t.next_run_at = next_run(t.trigger, t.timezone, now)
        db.commit()
    import asyncio

    for key in due:  # in the background: a slow web must not hold up the scheduler (context = this building)
        if key in _running:
            continue
        _running.add(key)
        job = asyncio.get_running_loop().create_task(_scheduled(key))
        _jobs.add(job)
        job.add_done_callback(_jobs.discard)
    _cleanup(now)
    return due


_running: set[str] = set()
_jobs: set = set()


async def _scheduled(key: str) -> None:
    try:
        await run_and_report(key, "schedule")
    except Exception:
        log.exception("atlas task %s failed to run", key)
    finally:
        _running.discard(key)


_last_cleanup: dict[str, float] = {}


def _cleanup(now: datetime) -> None:
    """Delete snapshot / screenshot files older than 30 days, except the ones pages and recent runs point to."""
    key = str(get_settings().data_dir)
    if time.monotonic() - _last_cleanup.get(key, 0.0) < 3600:
        return
    _last_cleanup[key] = time.monotonic()
    with SessionLocal() as db:
        keep = {p for row in db.execute(select(AtlasPage.snapshot_path, AtlasPage.screenshot_path)) for p in row if p}
    cutoff = (now - timedelta(days=FILE_DAYS)).timestamp()
    for folder in ("snapshots", "runs"):
        for f in (root() / folder).rglob("*"):
            if f.is_file() and f.stat().st_mtime < cutoff and str(f.relative_to(root())) not in keep:
                f.unlink(missing_ok=True)


def failure_report(db: Session, task_key: str) -> str:
    t = task(db, task_key)
    run = db.scalars(
        select(AtlasRun)
        .where(AtlasRun.task_id == t.id, AtlasRun.status.in_(("failed", "error")))
        .order_by(AtlasRun.created_at.desc())
        .limit(1)
    ).first()
    if run is None:
        return f"Úkol `{t.key}` zatím neselhal."
    v = version_row(db, t, run.version)
    now_snap = read_text(run.snapshot_path)
    out = [
        f"# Selhání `{t.key}` ({run.created_at:%d. %m. %H:%M}, verze {run.version})",
        f"krok: {run.step}\nchyba: {run.error}\nadresa: {run.url}",
        "## průběh\n" + "\n".join(run.logs[-30:]),
    ]
    site_row = db.get(AtlasSite, t.site_id)
    pages = db.scalars(select(AtlasPage).where(AtlasPage.site_id == site_row.id)).all()
    best = (
        max(
            pages,
            key=lambda p: difflib.SequenceMatcher(None, read_text(p.snapshot_path)[:3000], now_snap[:3000]).ratio(),
            default=None,
        )
        if now_snap
        else None
    )
    if best:
        out.append(
            f"## co se změnilo oproti uložené stránce `{best.key}`\n"
            + (snapshot_diff(read_text(best.snapshot_path), now_snap) or "(beze změny struktury)")
        )
    out.append("## stránka v okamžiku chyby (zkráceno)\n" + (now_snap[:6000] or "(bez snímku)"))
    out.append("## skript\n```js\n" + v.code[:8000] + "\n```")
    return "\n\n".join(out)
