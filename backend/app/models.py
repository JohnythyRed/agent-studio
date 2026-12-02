"""ORM models.

Schema changes go through Alembic: edit this file, then run
`alembic revision --autogenerate -m "..."` from the backend directory.
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator

from .db import Base


def new_id() -> str:
    return uuid.uuid4().hex


def utcnow() -> datetime:
    return datetime.now(UTC)


class UtcDateTime(TypeDecorator):
    """A timestamp that always comes back timezone-aware (UTC).

    SQLite drops the zone, so plain DateTime(timezone=True) reads back naive values and the API would
    send them without "Z" – browsers then show them in local time as if they were local (1–2 h off).
    Stored exactly like DateTime(timezone=True), so no migration is needed.
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if isinstance(value, datetime) and value.tzinfo is not None:
            value = value.astimezone(UTC)
        return value

    def process_result_value(self, value, dialect):
        if isinstance(value, datetime) and value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value


class AppSetting(Base):
    """Key/value store for app-wide settings (password hash, limits, pricing...)."""

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[Any] = mapped_column(JSON)


class Credential(Base):
    """An API key for a model provider. The secret is stored encrypted."""

    __tablename__ = "credentials"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    # The room the key belongs to (deleted with it); NULL = global key, used by knowledge bases
    # and as a fallback for rooms without their own key for a provider.
    room_id: Mapped[str | None] = mapped_column(
        ForeignKey("rooms.id", ondelete="CASCADE", use_alter=True), nullable=True, index=True
    )
    label: Mapped[str] = mapped_column(String(200))
    provider: Mapped[str] = mapped_column(String(50))
    base_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    secret_enc: Mapped[str] = mapped_column(Text)
    hint: Mapped[str] = mapped_column(String(20))
    # Preferred key for this provider within its scope (the room, or the global keys).
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)


class Agent(Base):
    """An agent always belongs to exactly one room (copy it to use it elsewhere)."""

    __tablename__ = "agents"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    room_id: Mapped[str] = mapped_column(ForeignKey("rooms.id", ondelete="CASCADE"), index=True)
    # Order within the room's team (pipeline / discussion order).
    position: Mapped[int] = mapped_column(Integer, default=0)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    system_prompt: Mapped[str] = mapped_column(Text, default="")
    provider: Mapped[str] = mapped_column(String(50), default="mock")
    model: Mapped[str] = mapped_column(String(200), default="demo")
    credential_id: Mapped[str | None] = mapped_column(ForeignKey("credentials.id", ondelete="SET NULL"), nullable=True)
    # Provider parameters: effort, temperature, max_tokens, refusal_fallback, ...
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    # [{"name": "web_search", "require_approval": false}, ...]
    tools: Mapped[list] = mapped_column(JSON, default=list)
    # MCP servers the agent may use: [{"server_id": "...", "tools": null (= all) | ["tool", ...]}]
    mcp: Mapped[list] = mapped_column(JSON, default=list)
    # [{"connector_id": ..., "tools": [operation ids] | None}] – APIs and databases the agent may use.
    connectors: Mapped[list] = mapped_column(JSON, default=list)
    # Prompt library: the agent's kinds (category ids – which prompts it may get) and the prompts it has.
    prompt_categories: Mapped[list] = mapped_column(JSON, default=list)
    prompts: Mapped[list] = mapped_column(JSON, default=list)
    # Skills (Skill ids) the agent may load with the use_skill tool (skills.py); the room may add more.
    skills: Mapped[list] = mapped_column(JSON, default=list)
    # Optional extra models: {"cheap": {provider, model, credential_id}, "strong": {provider, model,
    # credential_id, tool_errors, steps_ratio, on_review}} – see engine/routing.py.
    routing: Mapped[dict] = mapped_column(JSON, default=dict)
    max_steps: Mapped[int] = mapped_column(Integer, default=20)
    color: Mapped[str] = mapped_column(String(20), default="")
    # Current version number (see AgentVersion / versions.py).
    version: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow, onupdate=utcnow)


class Floor(Base):
    """A named group of rooms ("patro"), only for orientation on the Rooms page."""

    __tablename__ = "floors"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(200))
    position: Mapped[float] = mapped_column(Float, default=0.0)
    # Monthly spending limit (USD) of all the floor's rooms together; None = none.
    budget_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)


class Room(Base):
    """A group of agents working together under one orchestration strategy."""

    __tablename__ = "rooms"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    strategy: Mapped[str] = mapped_column(String(50), default="manager")
    # The floor it is shown on (a group of rooms; NULL = no floor).
    floor_id: Mapped[str | None] = mapped_column(
        ForeignKey("floors.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # The room's manager, created together with the room; it cannot be deleted.
    lead_agent_id: Mapped[str | None] = mapped_column(
        ForeignKey("agents.id", ondelete="SET NULL", use_alter=True), nullable=True
    )
    # Strategy-specific options, e.g. {"rounds": 2} for discussions.
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    # {"max_cost_usd": 1.0, "max_tokens": 200000}
    limits: Mapped[dict] = mapped_column(JSON, default=dict)
    approvals_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # Archived: kept but out of the way (no new runs). In the trash: hidden everywhere, restorable for 30 days.
    archived_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True, index=True)
    deleted_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # Knowledge bases (documents, RAG spaces, memories) the room's agents can use via tools.
    kb_ids: Mapped[list] = mapped_column(JSON, default=list)
    # Hierarchy (a tree): agents with the delegate_to_room tool can hand tasks to child rooms.
    parent_room_id: Mapped[str | None] = mapped_column(
        ForeignKey("rooms.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow, onupdate=utcnow)

    agents: Mapped[list["Agent"]] = relationship(
        foreign_keys="Agent.room_id",
        cascade="all, delete-orphan",
        order_by="Agent.position",
    )

    @property
    def members(self) -> list["Agent"]:
        """The team without the manager, in order."""
        return [a for a in self.agents if a.id != self.lead_agent_id]


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    room_id: Mapped[str] = mapped_column(ForeignKey("rooms.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(300), default="")
    # Owner: only they (and editors of the room) see the conversation. No FK: history outlives users.
    user_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow, onupdate=utcnow)
    # Archived: kept but out of the way (no new runs). In the trash: hidden everywhere, restorable for 30 days.
    archived_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True, index=True)
    deleted_by: Mapped[str | None] = mapped_column(String(32), nullable=True)


class Message(Base):
    """User prompts and final room answers, i.e. the visible conversation."""

    __tablename__ = "messages"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"))
    run_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    role: Mapped[str] = mapped_column(String(20))
    content: Mapped[str] = mapped_column(Text)
    agent_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # Files sent with the message, stored in the room workspace: [{"path", "name", "mime", "size"}]
    attachments: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)


class Run(Base):
    """One execution of a room in response to a user message."""

    __tablename__ = "runs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)  # who started it
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"))
    room_id: Mapped[str] = mapped_column(ForeignKey("rooms.id", ondelete="CASCADE"))
    # running | completed | failed | cancelled | limit_reached
    status: Mapped[str] = mapped_column(String(20), default="running")
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Workspace files created or changed during the run: [{path, size}]
    files: Mapped[list] = mapped_column(JSON, default=list)
    # Set when a parent room delegated this run (delegate_to_room); no FK, the parent may be deleted.
    parent_run_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    # What started it: None = you, or {"kind": "schedule"|"webhook"|"subroom", "name": ...}
    trigger: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Your rating of the answer (1–5 stars) and a note.
    rating: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rating_comment: Mapped[str] = mapped_column(Text, default="")
    # The run this one repeats ("Run again"), to compare them.
    rerun_of: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    # {agent id: version} of the agents as they were when the run started.
    agent_versions: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Structured answer when the room defines an output schema (room.config.output).
    output: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    # Per-request callback from the API: {"url", "secret_enc"}; called when the run finishes.
    callback: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    started_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)


class RunEvent(Base):
    """Persisted timeline of a run (streamed text deltas are not stored)."""

    __tablename__ = "run_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    type: Mapped[str] = mapped_column(String(50))
    agent_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)


class KnowledgeBase(Base):
    """A collection the agents of a room can search.

    kind = "documents": uploaded files, keyword (full-text) search and reading.
    kind = "vector":    RAG space – files are chunked and embedded; hybrid semantic + keyword search.
    kind = "memory":    notes the agents write themselves (memory_* tools), searchable later.
    """

    __tablename__ = "knowledge_bases"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    kind: Mapped[str] = mapped_column(String(20))
    # {"provider": "openai", "model": "text-embedding-3-small", "credential_id": null} or {} (no vectors)
    embedding: Mapped[dict] = mapped_column(JSON, default=dict)
    # {"size": 1500, "overlap": 200} in characters
    chunking: Mapped[dict] = mapped_column(JSON, default=dict)
    # Contextual chunks: {"enabled": false, "provider": ..., "model": ..., "credential_id": ...}
    contextual: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow, onupdate=utcnow)


class KBDocument(Base):
    __tablename__ = "kb_documents"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    kb_id: Mapped[str] = mapped_column(ForeignKey("knowledge_bases.id", ondelete="CASCADE"), index=True)
    filename: Mapped[str] = mapped_column(String(500))
    mime: Mapped[str] = mapped_column(String(100), default="")
    size: Mapped[int] = mapped_column(Integer, default=0)
    sha256: Mapped[str] = mapped_column(String(64))
    # pending | processing | ready | error
    status: Mapped[str] = mapped_column(String(20), default="pending")
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Extracted plain text (what kb_read returns) and per-section metadata such as page offsets.
    text: Mapped[str] = mapped_column(Text, default="")
    meta: Mapped[dict] = mapped_column(JSON, default=dict)
    chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    # Synced documents: the source and the item's key in it (path, URL, Drive file id).
    source_id: Mapped[str | None] = mapped_column(
        ForeignKey("kb_sources.id", ondelete="SET NULL"), nullable=True, index=True
    )
    source_key: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)


class KBSource(Base):
    """Where a knowledge base pulls documents from (knowledge/sync.py): folder, web, rss, gdrive."""

    __tablename__ = "kb_sources"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    kb_id: Mapped[str] = mapped_column(ForeignKey("knowledge_bases.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(200), default="")
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    # Fernet-encrypted JSON with credentials (Google client secret, refresh token).
    secret: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Automatic sync every N minutes; None = only on demand.
    interval_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # idle | syncing | ok | error
    status: Mapped[str] = mapped_column(String(20), default="idle")
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # {"added": n, "updated": n, "removed": n, "unchanged": n, "failed": n, "items": n}
    stats: Mapped[dict] = mapped_column(JSON, default=dict)
    last_sync_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    next_sync_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    user_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)


class KBChunk(Base):
    """A searchable piece of a document, or one memory note (document_id is NULL)."""

    __tablename__ = "kb_chunks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kb_id: Mapped[str] = mapped_column(ForeignKey("knowledge_bases.id", ondelete="CASCADE"), index=True)
    document_id: Mapped[str | None] = mapped_column(
        ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=True, index=True
    )
    position: Mapped[int] = mapped_column(Integer, default=0)
    text: Mapped[str] = mapped_column(Text)
    # LLM-written situating context (contextual chunks); indexed together with the text.
    context: Mapped[str] = mapped_column(Text, default="")
    # {"page": 3, "heading": "Ukončení nájmu"} for documents; {"agent": ..., "tags": [...]} for memories.
    meta: Mapped[dict] = mapped_column(JSON, default=dict)
    # float32 vector (L2-normalised) and the model that produced it.
    embedding: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    embedding_model: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow, onupdate=utcnow)


class UsageRecord(Base):
    """Spending outside runs (indexing: embeddings, contextual chunks). Counts toward monthly limits."""

    __tablename__ = "usage_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(30))  # embedding | contextual
    kb_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    model: Mapped[str] = mapped_column(String(300))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow, index=True)


class McpServer(Base):
    """An MCP (Model Context Protocol) server whose tools agents can use."""

    __tablename__ = "mcp_servers"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    # Unique; also forms the tool names the model sees (mcp_<name>_<tool>).
    name: Mapped[str] = mapped_column(String(100), unique=True)
    description: Mapped[str] = mapped_column(Text, default="")
    transport: Mapped[str] = mapped_column(String(20))  # stdio | http
    command: Mapped[str] = mapped_column(String(500), default="")
    args: Mapped[list] = mapped_column(JSON, default=list)
    url: Mapped[str] = mapped_column(String(1000), default="")
    # Encrypted JSON {"env": {...}, "headers": {...}} – tokens live here.
    secrets_enc: Mapped[str] = mapped_column(Text, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # MCP tools can do anything, so they need approval unless switched off.
    approval_default: Mapped[bool] = mapped_column(Boolean, default=True)
    # {"tool": {"enabled": false, "require_approval": true}}
    tool_overrides: Mapped[dict] = mapped_column(JSON, default=dict)
    # Last tool list fetched from the server: [{"name", "title", "description", "input_schema"}]
    tools_cache: Mapped[list] = mapped_column(JSON, default=list)
    tools_refreshed_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    timeout_s: Mapped[int] = mapped_column(Integer, default=120)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow, onupdate=utcnow)


class Schedule(Base):
    """A plan that starts runs of a room on a timetable and/or from a webhook."""

    __tablename__ = "schedules"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)  # runs belong to them
    room_id: Mapped[str] = mapped_column(ForeignKey("rooms.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    prompt: Mapped[str] = mapped_column(Text, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # {"type": "interval", "minutes": 60} | {"type": "daily", "time": "08:30"}
    # | {"type": "weekly", "days": [0, 2], "time": "08:30"} (0 = Monday) | {"type": "manual"}
    trigger: Mapped[dict] = mapped_column(JSON, default=dict)
    timezone: Mapped[str] = mapped_column(String(64), default="Europe/Prague")
    # "new": every run starts a fresh conversation; "ongoing": runs continue one conversation.
    conversation_mode: Mapped[str] = mapped_column(String(10), default="new")
    conversation_id: Mapped[str | None] = mapped_column(
        ForeignKey("conversations.id", ondelete="SET NULL"), nullable=True
    )
    # Nobody watches scheduled runs: True switches approvals off for them, False keeps the room setting
    # (risky tools then wait until you approve them in the UI).
    auto_approve: Mapped[bool] = mapped_column(Boolean, default=False)
    # Webhook: only a SHA-256 hash of the token is stored; the token is shown once when generated.
    webhook_token_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    webhook_hint: Mapped[str] = mapped_column(String(8), default="")
    next_run_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True, index=True)
    last_run_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    last_run_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    last_status: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)


class RunUsage(Base):
    """One model call of a run: the basis of the cost breakdown per agent and model."""

    __tablename__ = "run_usage"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    room_id: Mapped[str] = mapped_column(String(32), index=True)
    agent_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    agent_name: Mapped[str] = mapped_column(String(200), default="")
    provider: Mapped[str] = mapped_column(String(50), default="")
    model: Mapped[str] = mapped_column(String(300), default="")
    # main | cheap | strong | tool (spending of a tool, e.g. query embeddings)
    role: Mapped[str] = mapped_column(String(10), default="main")
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow, index=True)


class Role(Base):
    """A set of permission rules; see access.py for their meaning."""

    __tablename__ = "roles"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    description: Mapped[str] = mapped_column(Text, default="")
    # Administrators may do everything; the built-in administrator role cannot be changed or deleted.
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    builtin: Mapped[bool] = mapped_column(Boolean, default=False)
    # End users only: the simple chat (/chat) and nothing else – no designer pages or API (access.CHAT_ROUTES).
    chat_only: Mapped[bool] = mapped_column(Boolean, default=False)
    # [{"area": "rooms", "scope": "all"|"selected", "ids": [...], "level": "view"|"use"|"edit"}]
    rules: Mapped[list] = mapped_column(JSON, default=list)
    # Default monthly limits for its users (null = no own limit): {"monthly_cost_usd", "monthly_tokens"}
    limits: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)


class User(Base):
    """A member of this building: same id as the account (alpha database), which holds the password."""

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    username: Mapped[str] = mapped_column(String(100), unique=True)
    display_name: Mapped[str] = mapped_column(String(200), default="")
    password_hash: Mapped[str] = mapped_column(String(300))
    role_id: Mapped[str] = mapped_column(ForeignKey("roles.id", ondelete="RESTRICT"))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False)
    # The alpha administrator's own entry into this building (shown apart from regular members).
    via_alpha: Mapped[bool] = mapped_column(Boolean, default=False)
    language: Mapped[str] = mapped_column(String(5), default="cs")
    # Overrides the role's monthly limits when set.
    limits: Mapped[dict] = mapped_column(JSON, default=dict)
    # Where e-mail notifications go, and which events reach the user how: {kind: ["inapp", "chat", "email"]}.
    email: Mapped[str] = mapped_column(String(300), default="")
    notify_prefs: Mapped[dict] = mapped_column(JSON, default=dict)
    # Personal UI: pinned rooms, recently opened, menu order / hidden items, sorting (api/ui_prefs.py).
    ui_prefs: Mapped[dict] = mapped_column(JSON, default=dict)
    # Bumped on password change / deactivation: invalidates existing sessions.
    session_version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)

    role: Mapped[Role] = relationship(lazy="joined")


class ApiToken(Base):
    """A personal API key: acts as its user, with exactly the user's permissions."""

    __tablename__ = "api_tokens"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    # SHA-256 of the token; the token itself is shown only once.
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    hint: Mapped[str] = mapped_column(String(20), default="")
    expires_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    # Who created it when it was made for someone else (NULL = the user themselves).
    created_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # Expired early by hand: the key stops working but stays listed for the record.
    revoked_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    revoked_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)


class Webhook(Base):
    """An outgoing webhook of a room: Agent Studio POSTs run events to `url`, signed with `secret`."""

    __tablename__ = "webhooks"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    room_id: Mapped[str] = mapped_column(ForeignKey("rooms.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    url: Mapped[str] = mapped_column(String(2000))
    # run_finished | approval_required | question_asked
    events: Mapped[list] = mapped_column(JSON, default=lambda: ["run_finished"])
    # HMAC-SHA256 signing secret, encrypted (it is needed to sign, so it cannot be hashed).
    secret_enc: Mapped[str] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    last_status: Mapped[str] = mapped_column(String(300), default="")
    last_sent_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)


class AgentVersion(Base):
    """A saved state of an agent's configuration; a new one is written on every real change."""

    __tablename__ = "agent_versions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    snapshot: Mapped[dict] = mapped_column(JSON)
    user_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    note: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)


class ObjectVersion(Base):
    """A saved state of a room's settings or a custom tool (versions.py); agents have AgentVersion."""

    __tablename__ = "object_versions"
    __table_args__ = (Index("ix_object_versions_object", "kind", "object_id", "version"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # room | custom_tool
    kind: Mapped[str] = mapped_column(String(20))
    object_id: Mapped[str] = mapped_column(String(32))
    version: Mapped[int] = mapped_column(Integer)
    snapshot: Mapped[dict] = mapped_column(JSON)
    user_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    note: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)


class EvalSet(Base):
    """A test set of a room: tasks with expectations, run against the room to measure its quality."""

    __tablename__ = "eval_sets"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    room_id: Mapped[str] = mapped_column(ForeignKey("rooms.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    # Judge model {provider, model, credential_id}; empty = the room manager's model.
    judge: Mapped[dict] = mapped_column(JSON, default=dict)
    # Pass threshold for the judge's 0–10 score.
    pass_score: Mapped[float] = mapped_column(Float, default=7.0)
    user_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow, onupdate=utcnow)

    cases: Mapped[list["EvalCase"]] = relationship(cascade="all, delete-orphan", order_by="EvalCase.position")


class EvalCase(Base):
    __tablename__ = "eval_cases"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    set_id: Mapped[str] = mapped_column(ForeignKey("eval_sets.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    name: Mapped[str] = mapped_column(String(200), default="")
    input: Mapped[str] = mapped_column(Text)
    # Reference answer / what a good answer contains (for the judge); optional.
    expected: Mapped[str] = mapped_column(Text, default="")
    # Extra criteria for the judge; optional.
    criteria: Mapped[str] = mapped_column(Text, default="")
    # Deterministic checks: [{"type": "contains"|"not_contains"|"regex"|"json_schema"|"max_cost_usd"|
    # "max_tokens"|"status", "value": ...}]
    checks: Mapped[list] = mapped_column(JSON, default=list)


class EvalRun(Base):
    """One execution of a test set."""

    __tablename__ = "eval_runs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    set_id: Mapped[str] = mapped_column(ForeignKey("eval_sets.id", ondelete="CASCADE"), index=True)
    room_id: Mapped[str] = mapped_column(String(32), index=True)
    user_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # running | completed | failed | cancelled
    status: Mapped[str] = mapped_column(String(20), default="running")
    auto_approve: Mapped[bool] = mapped_column(Boolean, default=False)
    # {"cases", "passed", "failed", "errors", "avg_score", "cost_usd", "judge_cost_usd"}
    summary: Mapped[dict] = mapped_column(JSON, default=dict)
    agent_versions: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)

    results: Mapped[list["EvalResult"]] = relationship(cascade="all, delete-orphan", order_by="EvalResult.position")


class EvalResult(Base):
    __tablename__ = "eval_results"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    eval_run_id: Mapped[str] = mapped_column(ForeignKey("eval_runs.id", ondelete="CASCADE"), index=True)
    case_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    case_name: Mapped[str] = mapped_column(String(200), default="")
    run_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    conversation_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # pending | running | done | error
    status: Mapped[str] = mapped_column(String(20), default="pending")
    passed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    checks: Mapped[list] = mapped_column(JSON, default=list)  # [{"type", "passed", "detail"}]
    feedback: Mapped[str] = mapped_column(Text, default="")
    answer: Mapped[str] = mapped_column(Text, default="")
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    duration_s: Mapped[float | None] = mapped_column(Float, nullable=True)


class AuditEntry(Base):
    """Who did what and from where (audit.py). Never holds request bodies or secrets."""

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow, index=True)
    user_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    username: Mapped[str] = mapped_column(String(200), default="")
    # ui | api | channel | schedule | webhook | agent | system
    source: Mapped[str] = mapped_column(String(20), index=True)
    # token name, channel, schedule name, agent name …
    source_detail: Mapped[str] = mapped_column(String(300), default="")
    action: Mapped[str] = mapped_column(String(200), index=True)
    status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    target_type: Mapped[str] = mapped_column(String(40), default="")
    target_id: Mapped[str] = mapped_column(String(200), default="")
    target_name: Mapped[str] = mapped_column(String(300), default="")
    room_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    ip: Mapped[str] = mapped_column(String(64), default="")
    details: Mapped[dict] = mapped_column(JSON, default=dict)


class Task(Base):
    """A card on the task board: work for a room's team (tasks.py)."""

    __tablename__ = "tasks"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    room_id: Mapped[str] = mapped_column(ForeignKey("rooms.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text, default="")
    # backlog | in_progress | review | done
    status: Mapped[str] = mapped_column(String(20), default="backlog", index=True)
    # low | normal | high | urgent
    priority: Mapped[str] = mapped_column(String(10), default="normal")
    labels: Mapped[list] = mapped_column(JSON, default=list)
    due_date: Mapped[str | None] = mapped_column(String(10), nullable=True)  # YYYY-MM-DD
    # Earlier due dates, oldest first, when the task was postponed: [{due_date, at, by, by_name, reason}].
    # Only administrators may remove entries.
    due_history: Mapped[list] = mapped_column(JSON, default=list)
    position: Mapped[float] = mapped_column(Float, default=0.0)
    # Skip the review column: an approved-by-default task goes straight to done.
    needs_review: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    # ui | api | agent | channel
    source: Mapped[str] = mapped_column(String(20), default="ui")
    # Where the task came from, e.g. a chat thread to report back to.
    source_ref: Mapped[dict] = mapped_column(JSON, default=dict)
    conversation_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    run_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # Who the last run acted as.
    worked_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    result: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow, onupdate=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    done_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    # Subtasks: [{id, text, done, by, at}].
    checklist: Mapped[list] = mapped_column(JSON, default=list)
    # Ids of tasks (of any room) that must be done first.
    depends_on: Mapped[list] = mapped_column(JSON, default=list)
    # Repeats when done: {freq: daily|weekly|monthly|yearly, interval, until, next_id}.
    recurrence: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Occurrences of one recurring task share the id of the first one.
    series_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    # Archived: kept but out of the way (no new runs). In the trash: hidden everywhere, restorable for 30 days.
    archived_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True, index=True)
    deleted_by: Mapped[str | None] = mapped_column(String(32), nullable=True)


class TaskComment(Base):
    """Notes on a task: from people (feedback, questions) and from the system (run results, errors)."""

    __tablename__ = "task_comments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # user | agent | system
    kind: Mapped[str] = mapped_column(String(10), default="user")
    author: Mapped[str] = mapped_column(String(200), default="")
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)


class Connector(Base):
    """An external system agents may use (connectors/): an HTTP API described by OpenAPI, or a database."""

    __tablename__ = "connectors"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    # Unique; forms the tool names (api_<name>_<operation>, db_<name>_query).
    name: Mapped[str] = mapped_column(String(40), unique=True)
    description: Mapped[str] = mapped_column(Text, default="")
    # openapi | database | email
    kind: Mapped[str] = mapped_column(String(20))
    # openapi: {base_url, spec_url, auth: {type, name}, operations: {op_id: {enabled, approval}}}
    # database: {dialect, host, port, database, user, path, max_rows, timeout}
    # email: {host, port, security, username, from_address, from_name, signature, bcc_self, allowed_domains,
    #         max_attachment_mb, approval}
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    # The parsed OpenAPI document (database: empty).
    spec: Mapped[dict] = mapped_column(JSON, default=dict)
    # Fernet-encrypted JSON: API token / header value / password.
    secret: Mapped[str | None] = mapped_column(Text, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # Calls to this machine or the local network (set only by people who manage the app).
    allow_private: Mapped[bool] = mapped_column(Boolean, default=False)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow, onupdate=utcnow)


class Channel(Base):
    """A chat app connection of one room (channels/): Slack, Microsoft Teams or Discord. Only the room's
    manager speaks there; messages run as the linked app user who wrote them."""

    __tablename__ = "channels"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    room_id: Mapped[str] = mapped_column(ForeignKey("rooms.id", ondelete="CASCADE"), index=True)
    # slack | teams | discord
    kind: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(200), default="")
    # Non-secret settings: app/team ids, the channel for summaries, …
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    # Fernet-encrypted JSON: bot token, signing secret, public key, app password.
    secret: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The protective layer for messages from outside (channels/guard.py).
    guard: Mapped[dict] = mapped_column(JSON, default=dict)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    last_event_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)


class ChannelIdentity(Base):
    """A chat account linked to an app user (one per platform account)."""

    __tablename__ = "channel_identities"
    __table_args__ = (UniqueConstraint("kind", "team_id", "external_user_id", name="uq_channel_identity"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    # Workspace / guild / tenant the account belongs to ("" when the platform has none).
    team_id: Mapped[str] = mapped_column(String(200), default="")
    external_user_id: Mapped[str] = mapped_column(String(200))
    display_name: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)


class LinkCode(Base):
    """One-time code a user sends to the bot to link their chat account (stored as SHA-256 only)."""

    __tablename__ = "link_codes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    code_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(UtcDateTime())
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)


class ChannelThread(Base):
    """A chat thread (per user) mapped to an app conversation, and where to reply."""

    __tablename__ = "channel_threads"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    channel_id: Mapped[str] = mapped_column(ForeignKey("channels.id", ondelete="CASCADE"), index=True)
    thread_key: Mapped[str] = mapped_column(String(500))
    user_id: Mapped[str] = mapped_column(String(32))
    conversation_id: Mapped[str] = mapped_column(String(32))
    reply_ref: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow, onupdate=utcnow)


class ChannelMessage(Base):
    """Every message received from a channel and what happened to it (limits, blocks, runs)."""

    __tablename__ = "channel_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    channel_id: Mapped[str] = mapped_column(ForeignKey("channels.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    external_user_id: Mapped[str] = mapped_column(String(200), default="")
    at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow, index=True)
    # run | task | command | link | blocked | unlinked | ignored
    outcome: Mapped[str] = mapped_column(String(20))
    reason: Mapped[str] = mapped_column(String(500), default="")
    run_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    preview: Mapped[str] = mapped_column(String(300), default="")


class PromptCategory(Base):
    """A kind of agents (manager, developer, marketing…): only agents of the kind may get its prompts."""

    __tablename__ = "prompt_categories"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(Text, default="")
    # For every agent, whatever its kind (e.g. house style).
    universal: Mapped[bool] = mapped_column(Boolean, default=False)
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)


class PromptSnippet(Base):
    """A reusable piece of system prompt; agents that have it always get its current text."""

    __tablename__ = "prompt_snippets"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    category_id: Mapped[str] = mapped_column(ForeignKey("prompt_categories.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    content: Mapped[str] = mapped_column(Text, default="")
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow, onupdate=utcnow)


class Skill(Base):
    """A skill in the SKILL.md format (skills.py): instructions an agent loads only when a task needs them."""

    __tablename__ = "skills"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    # lowercase-with-dashes, unique: how agents and users call it (use_skill, "/name" in a message)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    description: Mapped[str] = mapped_column(Text, default="")
    body: Mapped[str] = mapped_column(Text, default="")
    # Supporting text files next to SKILL.md: {"relative/path.md": "content"}
    files: Mapped[dict] = mapped_column(JSON, default=dict)
    # Other front-matter fields (e.g. disable-model-invocation, argument-hint)
    meta: Mapped[dict] = mapped_column(JSON, default=dict)
    # Where it came from: {"kind": "manual|builtin|github|upload", "url", "path", "author", "license"}
    source: Mapped[dict] = mapped_column(JSON, default=dict)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow, onupdate=utcnow)


class PromptSnippetVersion(Base):
    """Every saved text of a prompt (who changed what, and when)."""

    __tablename__ = "prompt_snippet_versions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    snippet_id: Mapped[str] = mapped_column(ForeignKey("prompt_snippets.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(200))
    content: Mapped[str] = mapped_column(Text)
    author: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)


class Notification(Base):
    """An in-app notification of one user (notifications.py)."""

    __tablename__ = "notifications"
    __table_args__ = (
        Index("ix_notifications_user_created", "user_id", "created_at"),
        Index("ix_notifications_dedupe", "user_id", "dedupe_key"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(Text, default="")
    # A path in the app (without the building prefix), e.g. /tasks?task=…
    link: Mapped[str] = mapped_column(String(500), default="")
    room_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    # One notification per key (e.g. "due:<task>:<date>").
    dedupe_key: Mapped[str | None] = mapped_column(String(200), nullable=True)
    read_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)


class CustomTool(Base):
    """A tool made without code (custom_tools.py): an HTTP request template or Python run in the sandbox.

    Shared by the agents that have it (`Agent.tools` entry `custom:<id>`); the model sees it as `name`."""

    __tablename__ = "custom_tools"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    label: Mapped[str] = mapped_column(String(200), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    # http | python
    kind: Mapped[str] = mapped_column(String(20))
    # Input fields: [{name, type, description, required, enum, default}] → the JSON schema the model gets.
    params: Mapped[list] = mapped_column(JSON, default=list)
    # http: {method, url, query, headers, body_type, body, result_path, timeout, max_chars}; python: {code, timeout}
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    # Fernet-encrypted JSON {name: value} – used as {{secret.name}}, never returned or shown in results.
    secret: Mapped[str | None] = mapped_column(Text, nullable=True)
    requires_approval: Mapped[bool] = mapped_column(Boolean, default=True)
    # Private-network targets, set only by someone with server-level rights.
    allow_private: Mapped[bool] = mapped_column(Boolean, default=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow, onupdate=utcnow)


class RoomRecord(Base):
    """A row of a room's records (records.py): things agents keep track of across runs – found job offers,
    sent applications, reports … Rows of one table are numbered (#1, #2 …) and unique by a normalised key."""

    __tablename__ = "room_records"
    __table_args__ = (
        UniqueConstraint("room_id", "table_name", "key_norm", name="uq_room_record_key"),
        UniqueConstraint("room_id", "table_name", "number", name="uq_room_record_number"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    room_id: Mapped[str] = mapped_column(ForeignKey("rooms.id", ondelete="CASCADE"), index=True)
    table_name: Mapped[str] = mapped_column(String(64))
    number: Mapped[int] = mapped_column(Integer)
    key: Mapped[str] = mapped_column(String(500))
    # fold()ed key with collapsed spaces and punctuation: "ACME s.r.o. | Python dev" == "acme sro | python dev".
    key_norm: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(60), default="", index=True)
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    run_id: Mapped[str | None] = mapped_column(String(32), nullable=True)  # the run that last changed it
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow, onupdate=utcnow)


class Proposal(Base):
    """Something an agent wants to send or change outside the app – an e-mail, a reply to a review, a post,
    a price change, an offer – waiting in the approval queue for a person (proposals.py). Nothing leaves before."""

    __tablename__ = "proposals"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    room_id: Mapped[str] = mapped_column(ForeignKey("rooms.id", ondelete="CASCADE"), index=True)
    run_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    agent_name: Mapped[str] = mapped_column(String(200), default="")
    # email | review_reply | post | price_change | offer | calendar | export | other
    kind: Mapped[str] = mapped_column(String(30), index=True)
    title: Mapped[str] = mapped_column(String(300))
    # Kind-specific content, e.g. e-mail: {connector, to, subject, body, attachments}; editable before approval.
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    # [{"title": ..., "url": ...}] – where the facts in it come from.
    sources: Mapped[list] = mapped_column(JSON, default=list)
    # The record it belongs to, e.g. {"table": "leady", "key": "ACME | Plzeň"}.
    record: Mapped[dict] = mapped_column(JSON, default=dict)
    # pending | approved | rejected | sent | failed
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    edited: Mapped[bool] = mapped_column(Boolean, default=False)
    note: Mapped[str] = mapped_column(Text, default="")  # the person's feedback
    result: Mapped[str] = mapped_column(Text, default="")  # what happened on approval (sent, error …)
    decided_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow, index=True)


# --- Web atlas (atlas.py): what agents learned about websites, and the scripts built from it -------------------


class AtlasSite(Base):
    """A website the explorer has walked through (one per domain)."""

    __tablename__ = "atlas_sites"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    domain: Mapped[str] = mapped_column(String(255), unique=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    notes: Mapped[str] = mapped_column(Text, default="")  # bot protection, cookie banner, language …
    needs_login: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow, onupdate=utcnow)


class AtlasPage(Base):
    """A kind of page of a site (search results, product detail …), with its latest snapshot on disk."""

    __tablename__ = "atlas_pages"
    __table_args__ = (UniqueConstraint("site_id", "key", name="uq_atlas_page_key"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    site_id: Mapped[str] = mapped_column(ForeignKey("atlas_sites.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(80))
    page_type: Mapped[str] = mapped_column(String(60), default="")
    url_pattern: Mapped[str] = mapped_column(String(1000), default="")
    title: Mapped[str] = mapped_column(String(300), default="")
    purpose: Mapped[str] = mapped_column(Text, default="")
    snapshot_path: Mapped[str] = mapped_column(String(500), default="")  # relative to the atlas folder
    screenshot_path: Mapped[str] = mapped_column(String(500), default="")
    snapshot_hash: Mapped[str] = mapped_column(String(64), default="")
    explored_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)


class AtlasElement(Base):
    """A button / field / list on a page with several verified ways to find it (tried in order)."""

    __tablename__ = "atlas_elements"
    __table_args__ = (UniqueConstraint("page_id", "key", name="uq_atlas_element_key"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    page_id: Mapped[str] = mapped_column(ForeignKey("atlas_pages.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(80))
    purpose: Mapped[str] = mapped_column(Text, default="")
    role: Mapped[str] = mapped_column(String(60), default="")
    name: Mapped[str] = mapped_column(String(300), default="")
    locators: Mapped[list] = mapped_column(JSON, default=list)
    # Key of the list item this element sits in (e.g. price inside product-item): its locators are relative to it.
    within: Mapped[str] = mapped_column(String(80), default="")
    # "" | login | captcha | payment | order – a person does these (noVNC), never a script or an agent
    sensitive: Mapped[str] = mapped_column(String(20), default="")
    verified_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)


class AtlasTask(Base):
    """Something Jan wants done on a site, its steps, schedule and the active script version."""

    __tablename__ = "atlas_tasks"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    site_id: Mapped[str] = mapped_column(ForeignKey("atlas_sites.id", ondelete="CASCADE"), index=True)
    room_id: Mapped[str | None] = mapped_column(ForeignKey("rooms.id", ondelete="SET NULL"), nullable=True)
    user_id: Mapped[str | None] = mapped_column(String(32), nullable=True)  # runs (repairs) act as this user
    key: Mapped[str] = mapped_column(String(80), unique=True)
    description: Mapped[str] = mapped_column(Text, default="")
    params: Mapped[dict] = mapped_column(JSON, default=dict)  # {name: description}
    default_params: Mapped[dict] = mapped_column(JSON, default=dict)
    steps: Mapped[list] = mapped_column(JSON, default=list)  # [{action, page, element, value, note}]
    trigger: Mapped[dict] = mapped_column(JSON, default=dict)  # same format as schedules; {} = only on request
    timezone: Mapped[str] = mapped_column(String(60), default="Europe/Prague")
    next_run_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    active_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # draft | active | broken | repairing | needs_human
    status: Mapped[str] = mapped_column(String(20), default="draft")
    fail_streak: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow, onupdate=utcnow)


class AtlasScriptVersion(Base):
    __tablename__ = "atlas_script_versions"
    __table_args__ = (UniqueConstraint("task_id", "version", name="uq_atlas_script_version"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    task_id: Mapped[str] = mapped_column(ForeignKey("atlas_tasks.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    code: Mapped[str] = mapped_column(Text)
    note: Mapped[str] = mapped_column(Text, default="")
    author: Mapped[str] = mapped_column(String(200), default="")
    test_ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)


class AtlasRun(Base):
    """One run of a task's script (scheduled, on request, a test or a repair check)."""

    __tablename__ = "atlas_runs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    task_id: Mapped[str] = mapped_column(ForeignKey("atlas_tasks.id", ondelete="CASCADE"), index=True)
    version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    trigger: Mapped[str] = mapped_column(String(20), default="manual")  # schedule | manual | test | repair
    status: Mapped[str] = mapped_column(String(20))  # ok | failed | needs_human | error
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    result: Mapped[Any] = mapped_column(JSON, nullable=True)
    error: Mapped[str] = mapped_column(Text, default="")
    step: Mapped[str] = mapped_column(String(300), default="")
    url: Mapped[str] = mapped_column(String(1000), default="")
    snapshot_path: Mapped[str] = mapped_column(String(500), default="")
    screenshot_path: Mapped[str] = mapped_column(String(500), default="")
    logs: Mapped[list] = mapped_column(JSON, default=list)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow, index=True)
