"""FastAPI application entry point."""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import (
    buildings,
    versions,  # noqa: F401  (registers versioning of agents, rooms and custom tools)
)
from . import tasks as task_board
from .api import (
    agents,
    alpha,
    approvals,
    audit,
    auth,
    backup,
    catalog,
    channels,
    company,
    compare,
    connectors,
    credentials,
    custom_tools,
    dashboard,
    evals,
    floors,
    kb_sources,
    knowledge,
    mcp,
    notifications,
    prompts,
    proposals,
    records,
    rooms,
    runs,
    schedules,
    search,
    skills,
    sso,
    stats,
    system,
    tasks,
    templates,
    training,
    trash,
    ui_prefs,
    users,
    webhooks,
)
from .api import versions as version_api
from .audit import AuditMiddleware
from .bootstrap import bootstrap
from .buildings import BuildingMiddleware
from .channels import service as channel_service
from .channels.discord_gateway import gateway_manager
from .config import get_settings
from .engine.runner import manager, mark_interrupted_runs
from .evals import mark_interrupted_evals
from .knowledge.ingest import ingest_manager
from .knowledge.sync import sync_manager
from .mcp.client import mcp_manager
from .plugins import load_all
from .scheduler import scheduler
from .tools.browser import browser_manager

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    bootstrap()  # alpha database, main building, migrations of every building
    for b in buildings.all_buildings():
        with buildings.use(b):
            mark_interrupted_runs()
            mark_interrupted_evals()
            sync_manager.mark_interrupted()
    ingest_manager.start()
    if task_board.run_finished not in manager.finish_listeners:
        manager.finish_listeners.append(task_board.run_finished)
    from . import atlas

    if atlas.run_finished not in manager.finish_listeners:
        manager.finish_listeners.append(atlas.run_finished)
    if channel_service.on_task_event not in task_board.listeners:
        task_board.listeners.append(channel_service.on_task_event)
    sync_manager.start_loop()
    scheduler.start()
    gateway_manager.start()
    yield
    await gateway_manager.stop()
    await scheduler.stop()
    await sync_manager.stop()
    await manager.shutdown()
    await ingest_manager.stop()
    await mcp_manager.shutdown()
    await browser_manager.shutdown()


def create_app() -> FastAPI:
    load_all()
    settings = get_settings()
    app = FastAPI(title="Agent Studio", version="0.1.0", lifespan=lifespan)
    app.add_middleware(AuditMiddleware)
    # Outermost: picks the building (/b/<slug>/…) before anything else runs.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(BuildingMiddleware)
    for module in (
        audit,
        auth,
        alpha,
        backup,
        users,
        credentials,
        agents,
        floors,
        rooms,
        templates,
        catalog,
        schedules,
        webhooks,
        runs,
        approvals,
        dashboard,
        tasks,
        compare,
        evals,
        system,
        search,
        kb_sources,
        knowledge,
        mcp,
        notifications,
        stats,
        trash,
        training,
        ui_prefs,
        prompts,
        skills,
        connectors,
        records,
        proposals,
        company,
        custom_tools,
        version_api,
        channels,
    ):
        app.include_router(module.router)
    app.include_router(sso.router)
    app.include_router(schedules.hooks)
    app.include_router(channels.public)

    @app.get("/api/health")
    def health():
        return {"ok": True, "version": app.version}

    dist = settings.frontend_dist
    if dist.is_dir():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        def spa(full_path: str):
            if full_path.startswith("api/"):
                raise HTTPException(404)
            candidate = (dist / full_path).resolve()
            if full_path and candidate.is_file() and dist.resolve() in candidate.parents:
                return FileResponse(candidate)
            return FileResponse(dist / "index.html")

    return app


app = create_app()
