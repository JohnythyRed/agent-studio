"""Scenarios, the context they run with, and the runner.

A scenario is an async function decorated with @scenario(group, id, title). It gets a `T` with an
API client that acts as the user of the API key, helpers that create (and later clean up) test
rooms, run messages and wait for webhooks, and assertions. Scenarios adapt to the key's
permissions: where the user may not do something, they check that the API refuses it.
"""

import asyncio
import json
import time
import traceback
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

from . import store
from .receiver import Inbox, receiver

LEVELS = {"view": 1, "use": 2, "edit": 3}
PREFIX = "[tester]"
SCENARIO_TIMEOUT = 180


class Failure(AssertionError):
    pass


class Skipped(Exception):
    pass


@dataclass
class Scenario:
    id: str
    group: str
    title: dict[str, str]
    description: dict[str, str]
    fn: Callable[["T"], Awaitable[None]]
    admin_only: bool = False


@dataclass
class Group:
    id: str
    title: dict[str, str]
    description: dict[str, str]
    scenarios: list[Scenario] = field(default_factory=list)


GROUPS: dict[str, Group] = {}


def group(gid: str, title: dict[str, str], description: dict[str, str]) -> None:
    GROUPS.setdefault(gid, Group(gid, title, description))


def scenario(group_id: str, sid: str, title: dict[str, str], description: dict[str, str] | None = None):
    def wrap(fn):
        GROUPS[group_id].scenarios.append(
            Scenario(f"{group_id}.{sid}", group_id, title, description or {"cs": "", "en": ""}, fn)
        )
        return fn

    return wrap


class Api:
    """httpx client acting as the API key's user; every call is recorded for the result detail."""

    def __init__(self, base: str, token: str) -> None:
        self.base = base.rstrip("/")
        self.client = httpx.AsyncClient(
            base_url=self.base, headers={"Authorization": f"Bearer {token}"}, timeout=60, follow_redirects=False
        )
        self.calls: list[dict[str, Any]] = []

    async def request(self, method: str, path: str, **kw) -> httpx.Response:
        started = time.monotonic()
        resp = await self.client.request(method, path, **kw)
        body = kw.get("json")
        self.calls.append(
            {
                "method": method,
                "path": path,
                "status": resp.status_code,
                "ms": round((time.monotonic() - started) * 1000),
                "request": json.dumps(body, ensure_ascii=False)[:2000] if body is not None else None,
                "response": resp.text[:2000] if "json" in resp.headers.get("content-type", "") else None,
            }
        )
        return resp

    async def get(self, path: str, **kw):
        return await self.request("GET", path, **kw)

    async def post(self, path: str, **kw):
        return await self.request("POST", path, **kw)

    async def put(self, path: str, **kw):
        return await self.request("PUT", path, **kw)

    async def patch(self, path: str, **kw):
        return await self.request("PATCH", path, **kw)

    async def delete(self, path: str, **kw):
        return await self.request("DELETE", path, **kw)

    async def close(self) -> None:
        await self.client.aclose()


class T:
    """What a scenario works with."""

    def __init__(self, api: Api, me: dict[str, Any], callback_base: str) -> None:
        self.api = api
        # Scheme and host of Agent Studio (the target may include a building: …/b/<slug>).
        parts = httpx.URL(api.base)
        self.origin = f"{parts.scheme}://{parts.netloc.decode()}"
        self.me = me
        self.callback_base = callback_base.rstrip("/")
        self.lines: list[str] = []
        self._cleanups: list[Callable[[], Awaitable[Any]]] = []
        self._inboxes: list[Inbox] = []

    # --- permissions (mirror of the app's Principal) ---------------------------------------

    def level(self, area: str, item_id: str | None = None) -> int:
        if self.me.get("is_admin"):
            return LEVELS["edit"]
        best = 0
        for r in self.me.get("rules", []):
            if r["area"] == area and (r["scope"] == "all" or (item_id is not None and item_id in r["ids"])):
                best = max(best, LEVELS[r["level"]])
        return best

    def can(self, area: str, level: str, item_id: str | None = None) -> bool:
        return self.level(area, item_id) >= LEVELS[level]

    # --- reporting and assertions ------------------------------------------------------------

    def log(self, text: str) -> None:
        self.lines.append(text)

    def check(self, condition: Any, message: str) -> None:
        if not condition:
            raise Failure(message)
        self.log(f"✓ {message}")

    def status(self, resp: httpx.Response, *codes: int, what: str = "") -> Any:
        label = what or f"{resp.request.method} {resp.request.url.path}"
        if resp.status_code not in codes:
            raise Failure(
                f"{label}: expected HTTP {'/'.join(map(str, codes))}, got {resp.status_code}: {resp.text[:300]}"
            )
        self.log(f"✓ {label} → {resp.status_code}")
        if resp.content and "json" in resp.headers.get("content-type", ""):
            return resp.json()
        return None

    def skip(self, reason: str) -> None:
        raise Skipped(reason)

    def cleanup(self, fn: Callable[[], Awaitable[Any]]) -> None:
        self._cleanups.append(fn)

    async def run_cleanups(self) -> None:
        for fn in reversed(self._cleanups):
            try:
                await fn()
            except Exception as exc:  # cleanup must not hide the result
                self.log(f"cleanup failed: {exc}")
        self._cleanups.clear()
        for inbox in self._inboxes:
            receiver.close(inbox)

    # --- helpers --------------------------------------------------------------------------------

    def name(self, text: str) -> str:
        return f"{PREFIX} {text}"

    def inbox(self) -> tuple[str, Inbox]:
        box = receiver.new_inbox()
        self._inboxes.append(box)
        return f"{self.callback_base}/hooks/{box.key}", box

    async def room(self, name: str, strategy: str = "single", members: int = 0, **extra) -> dict[str, Any]:
        """A room with a demo (mock) manager and `members` demo agents; deleted after the scenario."""
        body = {"name": self.name(name), "strategy": strategy, **extra}
        resp = await self.api.post("/api/rooms", json=body)
        if resp.status_code == 409:  # room names are unique (e.g. a room left over from an interrupted run)
            body["name"] = f"{body['name']} {uuid.uuid4().hex[:4]}"
            resp = await self.api.post("/api/rooms", json=body)
        room = self.status(resp, 201, what="create room")
        self.cleanup(lambda: self.api.delete(f"/api/rooms/{room['id']}"))
        lead = agent_body("Manažer")
        self.status(await self.api.put(f"/api/agents/{room['lead_agent_id']}", json=lead), 200, what="set manager")
        room["members"] = []
        for i in range(members):
            m = self.status(
                await self.api.post(f"/api/rooms/{room['id']}/agents", json=agent_body(f"Člen {i + 1}")),
                201,
                what=f"add member {i + 1}",
            )
            room["members"].append(m)
        return room

    async def conversation(self, room_id: str) -> dict[str, Any]:
        return self.status(await self.api.post(f"/api/rooms/{room_id}/conversations", json={}), 201)

    async def send(self, room_id: str, text: str, conv_id: str | None = None, **extra) -> tuple[str, str]:
        if conv_id is None:
            conv_id = (await self.conversation(room_id))["id"]
        r = await self.api.post(f"/api/conversations/{conv_id}/messages", json={"text": text, **extra})
        data = self.status(r, 202, what="send message")
        return conv_id, data["run_id"]

    async def events(self, run_id: str, timeout: float = 90, on_event=None) -> list[dict[str, Any]]:
        """Follows the run's SSE stream until run_finished."""
        events: list[dict[str, Any]] = []

        async def follow() -> None:
            async with self.api.client.stream("GET", f"/api/runs/{run_id}/stream", timeout=None) as s:
                if s.status_code != 200:
                    raise Failure(f"stream: HTTP {s.status_code}")
                async for line in s.aiter_lines():
                    if not line.startswith("data: ") or line == "data: {}":
                        continue
                    event = json.loads(line[6:])
                    events.append(event)
                    if on_event:
                        await on_event(event)
                    if event["type"] == "run_finished":
                        return

        try:
            await asyncio.wait_for(follow(), timeout)
        except TimeoutError as exc:
            raise Failure(f"run {run_id} did not finish within {timeout:.0f} s") from exc
        self.log(f"✓ run {run_id}: {len(events)} events")
        return events

    async def run(self, room_id: str, text: str, **kw) -> dict[str, Any]:
        """Sends a message, follows the run and returns {run, events, answer}."""
        conv_id, run_id = await self.send(room_id, text, **kw)
        events = await self.events(run_id)
        run = self.status(await self.api.get(f"/api/runs/{run_id}"), 200, what="read run")
        conv = self.status(await self.api.get(f"/api/conversations/{conv_id}"), 200, what="read conversation")
        answers = [m for m in conv["messages"] if m["role"] == "assistant" and m.get("run_id") == run_id]
        return {
            "run": run.get("run", run),
            "events": events,
            "answer": answers[-1]["content"] if answers else "",
            "conversation_id": conv_id,
        }


def agent_body(name: str, **kw) -> dict[str, Any]:
    return {"name": name, "system_prompt": f"Jsi {name}. Odpovídej stručně.", "provider": "mock", "model": "demo", **kw}


# --- the runner ----------------------------------------------------------------------------------


@dataclass
class RunRequest:
    target: str
    token: str
    callback: str
    groups: list[str]


class Runner:
    def __init__(self) -> None:
        self.tasks: dict[str, asyncio.Task] = {}

    def is_running(self) -> bool:
        return any(not t.done() for t in self.tasks.values())

    async def start(self, req: RunRequest) -> str:
        api = Api(req.target, req.token)
        me_resp = await api.get("/api/auth/me")
        if me_resp.status_code != 200:
            await api.close()
            raise PermissionError(f"The API key was refused ({me_resp.status_code}): {me_resp.text[:200]}")
        me = me_resp.json()
        scenarios = [(s.id, s.group) for g in req.groups if g in GROUPS for s in GROUPS[g].scenarios]
        run_id = store.create_run(req.target, me["username"], req.groups, scenarios)
        self.tasks[run_id] = asyncio.create_task(self._run(run_id, req, api, me))
        return run_id

    def cancel(self, run_id: str) -> bool:
        task = self.tasks.get(run_id)
        if task is None or task.done():
            return False
        task.cancel()
        return True

    async def wait(self, run_id: str) -> None:
        task = self.tasks.get(run_id)
        if task:
            await asyncio.gather(task, return_exceptions=True)

    async def _run(self, run_id: str, req: RunRequest, api: Api, me: dict[str, Any]) -> None:
        counts = {"passed": 0, "failed": 0, "error": 0, "skipped": 0}
        status = "completed"
        version = ""
        try:
            health = await api.get("/api/health")
            version = health.json().get("version", "") if health.status_code == 200 else ""
            for g in req.groups:
                for sc in GROUPS.get(g, Group(g, {}, {})).scenarios:
                    outcome = await self._scenario(run_id, sc, api, me, req.callback)
                    counts[outcome] += 1
        except asyncio.CancelledError:
            status = "cancelled"
        finally:
            await api.close()
            store.finish_run(run_id, status, counts, version)
            if status == "cancelled":
                store.mark_interrupted()

    async def _scenario(self, run_id: str, sc: Scenario, api: Api, me: dict[str, Any], callback: str) -> str:
        t = T(api, me, callback)
        api.calls = []
        store.update_result(run_id, sc.id, status="running")
        started = time.monotonic()
        outcome, message = "passed", ""
        try:
            await asyncio.wait_for(sc.fn(t), SCENARIO_TIMEOUT)
        except Failure as exc:
            outcome, message = "failed", str(exc)
        except Skipped as exc:
            outcome, message = "skipped", str(exc)
        except TimeoutError:
            outcome, message = "error", f"Timed out after {SCENARIO_TIMEOUT} s"
        except asyncio.CancelledError:
            await t.run_cleanups()
            store.update_result(run_id, sc.id, status="skipped", message="Cancelled")
            raise
        except Exception as exc:
            outcome = "error"
            message = f"{type(exc).__name__}: {exc}"
            t.log(traceback.format_exc(limit=4))
        await t.run_cleanups()
        store.update_result(
            run_id,
            sc.id,
            status=outcome,
            message=message,
            duration=round(time.monotonic() - started, 2),
            log=t.lines,
            requests=api.calls[-80:],
        )
        return outcome


runner = Runner()
