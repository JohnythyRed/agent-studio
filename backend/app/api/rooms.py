import asyncio
import mimetypes

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, object_session

from .. import trash
from ..access import Principal
from ..attachments import MAX_UPLOAD_BYTES, store_upload
from ..config import get_settings
from ..db import get_db
from ..documents import preview
from ..engine.output import check_schema
from ..engine.review import MAX_ROUNDS_LIMIT, generate_critic_spec
from ..engine.runner import build_runtime, manager
from ..engine.strategies.workflow import WorkflowError
from ..engine.strategies.workflow import validate as validate_workflow
from ..keys import MissingCredential
from ..knowledge.service import record_indexing_usage
from ..models import Agent, Conversation, Floor, KnowledgeBase, Room, Skill
from ..names import check_room_capacity, ensure_unique, unique_name
from ..plugins import STRATEGIES
from ..providers.base import ProviderError
from ..settings_store import get_setting
from ..team import create_manager, default_model, next_position
from ..tools.base import ToolError, safe_path
from ..variables import BUILTINS, check_templates, check_variables, room_variables
from .auth import current, require_auth
from .guards import room_for, room_level
from .schemas import ConversationIn, ConversationOut, RoomAgent, RoomIn, RoomOut

router = APIRouter(prefix="/api/rooms", tags=["rooms"], dependencies=[Depends(require_auth)])


def _out(room: Room, p: Principal | None = None) -> RoomOut:
    agents = [
        RoomAgent(
            id=a.id,
            name=a.name,
            description=a.description,
            color=a.color,
            provider=a.provider,
            model=a.model,
            is_lead=a.id == room.lead_agent_id,
        )
        for a in room.agents
    ]
    db = object_session(room)
    provider, model = default_model(db, room.id)
    fields = {k: getattr(room, k) for k in RoomOut.model_fields if k not in ("agents", "default_model", "my_level")}
    parent = db.get(Room, room.parent_room_id) if room.parent_room_id else None
    if parent is not None and parent.deleted_at is not None:
        fields["parent_room_id"] = None  # a sub-room of a trashed room stands on its own (until it is restored)
    if p is not None and p.chat_only:
        fields["config"], fields["limits"] = {}, {}  # end users of the chat do not see how a room is built
    return RoomOut(
        **fields,
        agents=agents,
        default_model={"provider": provider, "model": model},
        my_level=room_level(p, room.id) if p else None,
    )


def _get(db: Session, room_id: str) -> Room:
    room = db.get(Room, room_id)
    if room is None:
        raise HTTPException(404, "Room not found")
    return room


def _apply(db: Session, room: Room, body: RoomIn, p: Principal) -> None:
    ensure_unique(db, Room.name, body.name, Room.deleted_at.is_(None), exclude_id=room.id, what="room")
    if body.strategy not in STRATEGIES:
        raise HTTPException(400, f"Unknown strategy '{body.strategy}'")
    workflow = body.config.get("workflow") if isinstance(body.config, dict) else None
    if workflow and room.id:
        try:
            body.config["workflow"] = validate_workflow(workflow, {a.id for a in room.agents})
        except WorkflowError as exc:
            raise HTTPException(400, f"Workflow: {exc}") from exc
    wants_net = (
        bool(((body.config or {}).get("sandbox") or {}).get("network")) if isinstance(body.config, dict) else False
    )
    had_net = bool(((room.config or {}).get("sandbox") or {}).get("network"))
    if wants_net and not had_net and not p.server_level("rooms", "edit"):
        raise HTTPException(403, "The sandbox with internet is only for trusted buildings")
    if isinstance(body.config, dict):
        try:
            if "variables" in body.config:
                body.config["variables"] = check_variables(body.config["variables"])
            if "task_templates" in body.config:
                body.config["task_templates"] = check_templates(body.config["task_templates"])
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    schema = (body.config.get("output") or {}).get("schema") if isinstance(body.config, dict) else None
    if schema:
        try:
            check_schema(schema)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    for kb_id in set(body.kb_ids) - set(room.kb_ids or []):
        # Only knowledge bases you can see may be given to a room.
        if db.get(KnowledgeBase, kb_id) is None or not p.can("knowledge", "view", kb_id):
            raise HTTPException(400, f"Knowledge base {kb_id} not found")
    if body.parent_room_id and body.parent_room_id != room.parent_room_id:
        # The parent's agents may delegate here: you must be allowed to edit that room too.
        if not p.can("rooms", "edit", body.parent_room_id):
            raise HTTPException(400, "Parent room not found")
    if body.parent_room_id:
        parent = db.get(Room, body.parent_room_id)
        if parent is None:
            raise HTTPException(400, "Parent room not found")
        # The hierarchy is a tree: a room cannot sit under itself or under one of its descendants.
        seen = set()
        while parent is not None and parent.id not in seen:
            if parent.id == room.id:
                raise HTTPException(400, "A room cannot be placed under itself or its own sub-room")
            seen.add(parent.id)
            parent = db.get(Room, parent.parent_room_id) if parent.parent_room_id else None
    if "floor_id" in body.model_fields_set and body.floor_id != room.floor_id:
        if body.floor_id is not None and db.get(Floor, body.floor_id) is None:
            raise HTTPException(400, "Floor not found")
        room.floor_id = body.floor_id
    if isinstance(body.config, dict) and "skills" in body.config:
        # Skills every agent of the room gets (only existing ones).
        wanted = body.config.get("skills") or []
        if not isinstance(wanted, list):
            raise HTTPException(400, "config.skills must be a list of skill ids")
        body.config["skills"] = [s for s in dict.fromkeys(map(str, wanted)) if db.get(Skill, s) is not None]
    if isinstance(body.config, dict):
        # Approval rules have their own endpoints (api/approvals.py): a PUT keeps them as they are.
        body.config = {k: v for k, v in body.config.items() if k != "approval_rules"}
        if (room.config or {}).get("approval_rules"):
            body.config["approval_rules"] = room.config["approval_rules"]
    for key in (
        "name",
        "description",
        "strategy",
        "config",
        "limits",
        "approvals_enabled",
        "kb_ids",
        "parent_room_id",
    ):
        setattr(room, key, getattr(body, key))


@router.get("", response_model=list[RoomOut])
def list_rooms(p: Principal = Depends(current), db: Session = Depends(get_db)):
    rooms = db.scalars(select(Room).order_by(Room.updated_at.desc()))
    return [_out(r, p) for r in rooms if p.can("rooms", "view", r.id)]


@router.post("", response_model=RoomOut, status_code=201)
def create_room(body: RoomIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    p.require("rooms", "edit")
    check_room_capacity(db)
    room = Room()
    _apply(db, room, body, p)
    db.add(room)
    db.flush()
    # Every room starts with its manager.
    create_manager(db, room)
    db.commit()
    db.refresh(room)
    return _out(room, p)


@router.get("/{room_id}", response_model=RoomOut)
def get_room(room_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    return _out(room_for(db, p, room_id), p)


@router.get("/{room_id}/variables")
def room_variable_values(room_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """Every {{variable}} the room's runs see, with where it comes from (built-in, a parent room, the room)."""
    room = room_for(db, p, room_id)
    values = room_variables(db, room, lang=get_setting(db, "language") or "cs")
    origin: dict[str, dict] = {}
    node, seen = room, set()
    while node is not None and node.id not in seen:
        seen.add(node.id)
        for var in (node.config or {}).get("variables") or []:
            origin.setdefault(var.get("name"), {"room_id": node.id, "room_name": node.name})
        node = db.get(Room, node.parent_room_id) if node.parent_room_id else None
    return [
        {"name": name, "value": value, "builtin": name in BUILTINS, **(origin.get(name) or {})}
        for name, value in values.items()
    ]


@router.put("/{room_id}", response_model=RoomOut)
def update_room(room_id: str, body: RoomIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    room = room_for(db, p, room_id, "edit")
    _apply(db, room, body, p)
    db.commit()
    return _out(room, p)


@router.delete("/{room_id}", status_code=204)
def delete_room(room_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """Into the trash (restorable for 30 days) with its conversations and tasks; sub-rooms stay (top-level)."""
    room = room_for(db, p, room_id, "edit")
    if any(ctx.room_id == room.id and not ctx.done for ctx in manager.active.values()):
        raise HTTPException(409, "The room is working – stop the run first")
    trash.trash(room, p.user_id)
    db.commit()


# --- conversations -----------------------------------------------------------------


@router.get("/{room_id}/conversations", response_model=list[ConversationOut])
def list_conversations(
    room_id: str, archived: bool = False, p: Principal = Depends(current), db: Session = Depends(get_db)
):
    room_for(db, p, room_id, "use")
    query = select(Conversation).where(Conversation.room_id == room_id, Conversation.deleted_at.is_(None))
    query = query.where(Conversation.archived_at.is_not(None) if archived else Conversation.archived_at.is_(None))
    if not p.can("rooms", "edit", room_id):
        query = query.where(Conversation.user_id == p.user_id)  # everybody sees their own
    return db.scalars(query.order_by(Conversation.updated_at.desc())).all()


@router.post("/{room_id}/conversations", response_model=ConversationOut, status_code=201)
def create_conversation(
    room_id: str, body: ConversationIn, p: Principal = Depends(current), db: Session = Depends(get_db)
):
    room_for(db, p, room_id, "use")
    conv = Conversation(room_id=room_id, title=body.title, user_id=p.user_id)
    db.add(conv)
    db.commit()
    return conv


# --- workspace files -----------------------------------------------------------------


@router.get("/{room_id}/files")
def list_files(room_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    room_for(db, p, room_id, "use")
    root = get_settings().workspaces_dir / room_id
    if not root.is_dir():
        return []
    return [
        {"path": str(p.relative_to(root)), "size": p.stat().st_size, "modified": p.stat().st_mtime}
        for p in sorted(root.rglob("*"))
        if p.is_file()
    ]


# Types the browser may show inline. Served with a CSP sandbox so nothing in them can run
# scripts in the app's origin; everything else (HTML, SVG…) is always a download.
# PDFs are the exception: Chrome refuses to open its PDF viewer in a sandboxed document, and the
# viewer runs in its own process without access to the app's origin anyway.
INLINE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp", "application/pdf", "text/plain"}


@router.get("/{room_id}/files/{path:path}")
def download_file(
    room_id: str, path: str, inline: bool = False, p: Principal = Depends(current), db: Session = Depends(get_db)
):
    room_for(db, p, room_id, "use")
    try:
        target = safe_path(get_settings().workspaces_dir / room_id, path)
    except ToolError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not target.is_file():
        raise HTTPException(404, "File not found")
    media = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    if inline and media in INLINE_TYPES:
        headers = {"X-Content-Type-Options": "nosniff"}
        if media != "application/pdf":
            headers["Content-Security-Policy"] = "sandbox"
        return FileResponse(
            target, media_type=media, filename=target.name, content_disposition_type="inline", headers=headers
        )
    return FileResponse(target, media_type=media, filename=target.name, content_disposition_type="attachment")


@router.get("/{room_id}/preview/{path:path}")
async def preview_file(room_id: str, path: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """What the UI needs to show a workspace file: text, Markdown, table rows or just its kind."""
    room_for(db, p, room_id, "use")
    try:
        target = safe_path(get_settings().workspaces_dir / room_id, path)
    except ToolError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not target.is_file():
        raise HTTPException(404, "File not found")
    try:
        return {"path": path, **await asyncio.to_thread(preview, target)}
    except Exception as exc:  # broken or unsupported file content
        return {"path": path, "name": target.name, "size": target.stat().st_size, "kind": "binary", "error": str(exc)}


class CriticIn(BaseModel):
    brief: str = Field(min_length=3, max_length=20000)
    min_rounds: int = Field(1, ge=1, le=MAX_ROUNDS_LIMIT)
    max_rounds: int = Field(3, ge=1, le=MAX_ROUNDS_LIMIT)


@router.post("/{room_id}/critic/generate", status_code=201)
async def generate_critic(room_id: str, body: CriticIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """Create a critic agent with criteria tailored to `brief` and turn the quality loop on."""
    room = room_for(db, p, room_id, "edit")
    lead = db.get(Agent, room.lead_agent_id) if room.lead_agent_id else None
    if lead is None:
        raise HTTPException(400, "The room has no manager")
    try:
        rt = build_runtime(db, lead, room)
        spec = await generate_critic_spec(
            rt, body.brief, lambda model, usage: record_indexing_usage(db, "critic", None, model, usage, p.user_id)
        )
    except (MissingCredential, ProviderError) as exc:
        raise HTTPException(400, str(exc)) from exc
    spec["name"] = unique_name(db, Agent.name, spec.get("name") or "Critic", Agent.room_id == room.id, limit=200)
    critic = Agent(
        room_id=room.id,
        position=next_position(db, room.id),
        provider=lead.provider,
        model=lead.model,
        credential_id=lead.credential_id,
        params=dict(lead.params or {}),
        tools=[{"name": "list_files"}, {"name": "read_file"}],
        mcp=[],
        max_steps=10,
        color="#e5484d",
        **spec,
    )
    db.add(critic)
    db.flush()
    review = dict((room.config or {}).get("review") or {})
    review.update(enabled=True, critic_agent_id=critic.id, min_rounds=body.min_rounds)
    review["max_rounds"] = max(body.max_rounds, body.min_rounds)
    room.config = {**(room.config or {}), "review": review}
    db.commit()
    db.refresh(room)
    return {"agent_id": critic.id, "room": _out(room, p)}


@router.post("/{room_id}/uploads", status_code=201)
async def upload_files(
    room_id: str, files: list[UploadFile], p: Principal = Depends(current), db: Session = Depends(get_db)
):
    """Store files in the room workspace (uploads/) to attach them to a message."""
    room_for(db, p, room_id, "use")
    workspace = get_settings().workspaces_dir / room_id
    stored = []
    for upload in files:
        data = await upload.read()
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(400, f"{upload.filename}: larger than {MAX_UPLOAD_BYTES // 1024 // 1024} MB")
        stored.append(store_upload(workspace, upload.filename or "file", data))
    return stored
