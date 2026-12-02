"""Tester web app: settings (target, API key), scenario groups, runs and their results."""

from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlparse

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import (
    report,
    scenarios,  # noqa: F401  (registers the groups)
    store,
)
from .config import DEFAULT_CALLBACK, DEFAULT_TARGET, PRESET_TOKEN
from .framework import GROUPS, RunRequest, runner
from .receiver import receiver

STATIC = Path(__file__).parent / "static"

# The API key lives in memory; with "remember" it is also stored encrypted in the data dir.
_state: dict[str, str | None] = {"token": None}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    store.init()
    store.mark_interrupted()
    _state["token"] = PRESET_TOKEN or store.load_token()
    yield
    for run_id in list(runner.tasks):
        runner.cancel(run_id)


app = FastAPI(title="Agent Studio Tester", version="0.1.0", lifespan=lifespan)


class ConfigIn(BaseModel):
    target: str = Field(min_length=1, max_length=500)
    callback: str = Field(min_length=1, max_length=500)
    token: str | None = Field(None, max_length=500)  # None keeps the current key, "" forgets it
    remember: bool = False


class RunIn(BaseModel):
    groups: list[str] = Field(min_length=1)


def _config() -> dict:
    token = _state["token"]
    return {
        "target": store.get_setting("target", DEFAULT_TARGET),
        "callback": store.get_setting("callback", DEFAULT_CALLBACK),
        "has_token": bool(token),
        "token_hint": f"{token[:5]}…{token[-4:]}" if token else None,
        "remembered": bool(store.get_setting("token")),
    }


def _valid_url(value: str) -> str:
    parsed = urlparse(value.strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise HTTPException(400, f"Invalid URL '{value}'")
    return value.strip().rstrip("/")


async def _whoami(target: str, token: str) -> dict:
    try:
        async with httpx.AsyncClient(base_url=target, timeout=15) as client:
            r = await client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    except httpx.HTTPError as exc:
        raise HTTPException(400, f"Agent Studio is not reachable at {target}: {exc}") from exc
    if r.status_code == 401:
        raise HTTPException(400, "Agent Studio refused the API key")
    if r.status_code != 200:
        raise HTTPException(400, f"Agent Studio answered {r.status_code}: {r.text[:200]}")
    return r.json()


@app.get("/api/config")
async def get_config():
    cfg = _config()
    cfg["user"] = None
    if _state["token"]:
        try:
            cfg["user"] = await _whoami(cfg["target"], _state["token"])
        except HTTPException as exc:
            cfg["error"] = exc.detail
    return cfg


@app.put("/api/config")
async def put_config(body: ConfigIn):
    target, callback = _valid_url(body.target), _valid_url(body.callback)
    token = _state["token"] if body.token is None else (body.token.strip() or None)
    user = await _whoami(target, token) if token else None
    store.set_setting("target", target)
    store.set_setting("callback", callback)
    _state["token"] = token
    store.save_token(token if body.remember else None)
    return {**_config(), "user": user}


@app.get("/api/groups")
def groups():
    return [
        {
            "id": g.id,
            "title": g.title,
            "description": g.description,
            "scenarios": [{"id": s.id, "title": s.title, "description": s.description} for s in g.scenarios],
        }
        for g in GROUPS.values()
    ]


@app.get("/api/runs")
def list_runs():
    return store.list_runs()


@app.post("/api/runs", status_code=201)
async def start_run(body: RunIn):
    if not _state["token"]:
        raise HTTPException(400, "Enter the API key from Agent Studio first")
    unknown = [g for g in body.groups if g not in GROUPS]
    if unknown:
        raise HTTPException(400, f"Unknown groups: {', '.join(unknown)}")
    if runner.is_running():
        raise HTTPException(409, "A test run is already in progress")
    cfg = _config()
    req = RunRequest(target=cfg["target"], token=_state["token"], callback=cfg["callback"], groups=body.groups)
    try:
        run_id = await runner.start(req)
    except PermissionError as exc:
        raise HTTPException(400, str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(400, f"Agent Studio is not reachable: {exc}") from exc
    return store.get_run(run_id)


@app.get("/api/runs/{run_id}")
def get_run(run_id: str):
    run = store.get_run(run_id)
    if run is None:
        raise HTTPException(404, "Run not found")
    return run


@app.get("/api/runs/{run_id}/report")
def run_report(run_id: str, lang: str = "cs"):
    """Summary by group, every scenario, the endpoints hit and every API call."""
    run = store.get_run(run_id)
    if run is None:
        raise HTTPException(404, "Run not found")
    return report.build(run, lang)


@app.get("/api/runs/{run_id}/export.csv")
def export_csv(run_id: str, kind: str = "scenarios", lang: str = "cs", delimiter: str = ";"):
    if kind not in report.KINDS:
        raise HTTPException(400, f"kind must be one of {', '.join(report.KINDS)}")
    if delimiter not in (";", ","):
        raise HTTPException(400, "delimiter must be ';' or ','")
    run = store.get_run(run_id)
    if run is None:
        raise HTTPException(404, "Run not found")
    body = report.to_csv(report.build(run, lang), kind, delimiter)
    name = f"tester-{run_id}-{kind}.csv"
    return Response(
        body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@app.post("/api/runs/{run_id}/cancel")
def cancel_run(run_id: str):
    return {"cancelled": runner.cancel(run_id)}


@app.delete("/api/runs/{run_id}", status_code=204)
def delete_run(run_id: str):
    if run_id in runner.tasks and not runner.tasks[run_id].done():
        raise HTTPException(409, "The run is still in progress")
    store.delete_run(run_id)


@app.post("/hooks/{key}")
async def hook(key: str, request: Request):
    """Webhooks from Agent Studio during the callback scenarios."""
    body = await request.body()
    if not receiver.deliver(key, dict(request.headers), body):
        return JSONResponse({"error": "unknown inbox"}, status_code=404)
    return {"ok": True}


# A tiny API with an OpenAPI description, for the connector scenario.
@app.get("/fixtures/openapi.json")
def fixture_spec(request: Request):
    base = str(request.base_url).rstrip("/")
    return {
        "openapi": "3.0.0",
        "info": {"title": "Tester shop", "version": "1"},
        "servers": [{"url": f"{base}/fixtures/api"}],
        "paths": {
            "/orders/{id}": {
                "get": {
                    "operationId": "getOrder",
                    "summary": "Get an order",
                    "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "integer"}}],
                }
            }
        },
    }


@app.get("/fixtures/api/orders/{order_id}")
def fixture_order(order_id: int, request: Request):
    if request.headers.get("x-api-key") != "tester-key":
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    return {"id": order_id, "state": "shipped"}


@app.get("/api/health")
def health():
    return {"ok": True}


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC / "index.html")
