from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --- credentials ------------------------------------------------------------------


class CredentialOut(ORM):
    id: str
    room_id: str | None
    label: str
    provider: str
    base_url: str | None
    hint: str
    is_default: bool
    created_at: datetime


class CredentialCreate(BaseModel):
    room_id: str | None = None  # None = global key
    label: str = Field(min_length=1, max_length=200)
    provider: str
    secret: str = ""
    base_url: str | None = None
    is_default: bool = False


class CredentialUpdate(BaseModel):
    label: str | None = None
    secret: str | None = None  # only when replacing the key
    base_url: str | None = None
    is_default: bool | None = None


class CredentialTest(BaseModel):
    provider: str
    secret: str = ""
    base_url: str | None = None


# --- agents -------------------------------------------------------------------------


class AgentTool(BaseModel):
    name: str
    require_approval: bool | None = None  # None = the tool's default
    # This agent's wording of the tool for the model (None = the tool's own); the code never changes.
    description: str | None = Field(None, max_length=4000)
    param_descriptions: dict[str, str] | None = None

    @field_validator("param_descriptions")
    @classmethod
    def _short(cls, v: dict[str, str] | None) -> dict[str, str] | None:
        if v is None:
            return None
        return {str(k)[:100]: str(text)[:2000] for k, text in list(v.items())[:50] if str(text).strip()} or None


class AgentMcp(BaseModel):
    server_id: str
    tools: list[str] | None = None  # None = all tools of the server


class AgentConnector(BaseModel):
    connector_id: str
    tools: list[str] | None = None  # None = all enabled operations


class ModelChoice(BaseModel):
    provider: str
    model: str = Field("", max_length=200)  # empty = not configured
    credential_id: str | None = None


class StrongChoice(ModelChoice):
    tool_errors: int = Field(2, ge=0, le=20)  # failed tool calls in a row; 0 = off
    steps_ratio: float = Field(0.5, ge=0, le=1)  # share of max_steps used; 0 = off
    on_review: bool = True  # when the critic rejects the answer


class AgentRouting(BaseModel):
    cheap: ModelChoice | None = None
    strong: StrongChoice | None = None


class AgentIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    system_prompt: str = ""
    provider: str = "mock"
    model: str = "demo"
    credential_id: str | None = None
    params: dict[str, Any] = {}
    tools: list[AgentTool] = []
    mcp: list[AgentMcp] = []
    connectors: list[AgentConnector] = []
    # Prompt library: the agent's kinds (category ids) and its prompts (prompt ids from those kinds).
    prompt_categories: list[str] = Field(default_factory=list, max_length=20)
    prompts: list[str] = Field(default_factory=list, max_length=50)
    # Skills (Skill ids) the agent may load with use_skill.
    skills: list[str] = Field(default_factory=list, max_length=50)
    routing: AgentRouting = AgentRouting()
    max_steps: int = Field(20, ge=1, le=200)
    color: str = ""


class AgentOut(ORM, AgentIn):
    id: str
    room_id: str
    position: int
    version: int = 0
    is_lead: bool = False
    created_at: datetime
    updated_at: datetime


# --- rooms --------------------------------------------------------------------------


class RoomIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    strategy: str = "manager"
    config: dict[str, Any] = {}
    limits: dict[str, Any] = {}
    approvals_enabled: bool = True
    kb_ids: list[str] = []
    parent_room_id: str | None = None
    # Applied only when sent (older clients leave the floor as it is).
    floor_id: str | None = None


class RoomAgent(BaseModel):
    id: str
    name: str
    description: str
    color: str
    provider: str
    model: str
    is_lead: bool


class RoomOut(ORM):
    id: str
    name: str
    description: str
    strategy: str
    lead_agent_id: str | None
    agents: list[RoomAgent]
    # Model for new agents: the best provider with a key in this room or a global key.
    default_model: dict[str, str]
    config: dict[str, Any]
    limits: dict[str, Any]
    approvals_enabled: bool
    kb_ids: list[str]
    parent_room_id: str | None
    floor_id: str | None = None
    archived_at: datetime | None = None
    # Your access to it: view | use | edit
    my_level: str | None = None
    created_at: datetime
    updated_at: datetime


# --- conversations & runs -------------------------------------------------------


class ConversationOut(ORM):
    id: str
    room_id: str
    user_id: str | None = None
    title: str
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None = None


class ConversationIn(BaseModel):
    title: str = ""


class MessageOut(ORM):
    id: str
    run_id: str | None
    role: str
    content: str
    agent_id: str | None
    attachments: list[dict[str, Any]] = []
    created_at: datetime


class RunOut(ORM):
    id: str
    user_id: str | None = None
    conversation_id: str
    room_id: str
    status: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    error: str | None
    files: list[dict] = []
    parent_run_id: str | None = None
    trigger: dict | None = None
    rating: int | None = None
    rating_comment: str = ""
    rerun_of: str | None = None
    output: Any = None
    agent_versions: dict[str, int] | None = None
    started_at: datetime
    finished_at: datetime | None


class AttachmentRef(BaseModel):
    path: str
    name: str
    mime: str = ""
    size: int = 0


class SendMessage(BaseModel):
    text: str = Field(min_length=1, max_length=200_000)
    attachments: list[AttachmentRef] = Field(default=[], max_length=20)
    # Optional: POST the result here when the run finishes (signed with callback_secret if given).
    callback_url: str | None = Field(None, max_length=2000)
    callback_secret: str | None = Field(None, min_length=8, max_length=200)


class WebhookIn(BaseModel):
    name: str = Field("", max_length=200)
    url: str = Field(min_length=8, max_length=2000)
    events: list[Literal["run_finished", "approval_required", "question_asked"]] = ["run_finished"]
    enabled: bool = True


class ApprovalDecision(BaseModel):
    approved: bool


class AgentCopy(BaseModel):
    room_id: str
    name: str | None = None


class AgentOrder(BaseModel):
    agent_ids: list[str]


class QuestionAnswer(BaseModel):
    answer: str = Field(max_length=20000)


class ToggleApprovals(BaseModel):
    enabled: bool


# --- auth & settings ---------------------------------------------------------------


USERNAME = r"^[a-zA-Z0-9._-]{2,50}$"


class SetupIn(BaseModel):
    username: str = Field("admin", pattern=USERNAME)
    password: str = Field(min_length=6, max_length=200)
    display_name: str = Field("", max_length=200)
    language: Literal["cs", "en"] = "cs"


class LoginIn(BaseModel):
    username: str = "admin"
    password: str


class MeUpdate(BaseModel):
    display_name: str | None = Field(None, max_length=200)
    language: Literal["cs", "en"] | None = None


class LimitsIn(BaseModel):
    monthly_cost_usd: float | None = Field(None, ge=0)
    monthly_tokens: int | None = Field(None, ge=0)


class RuleIn(BaseModel):
    area: str
    scope: Literal["all", "selected"] = "all"
    ids: list[str] = []
    level: str


class RoleIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = ""
    rules: list[RuleIn] = []
    limits: LimitsIn = LimitsIn()
    # Its users get only the simple chat (/chat); rules beyond using rooms do not apply to them.
    chat_only: bool = False


class UserIn(BaseModel):
    username: str = Field(pattern=USERNAME)
    display_name: str = Field("", max_length=200)
    role_id: str
    active: bool = True
    language: Literal["cs", "en"] = "cs"
    limits: LimitsIn = LimitsIn()
    # Only on create / reset: a temporary password the user must change at first login.
    password: str | None = Field(None, min_length=6, max_length=200)


class TokenIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    expires_at: datetime | None = None


class PasswordChange(BaseModel):
    current: str
    new: str = Field(min_length=6, max_length=200)


class SettingsUpdate(BaseModel):
    language: str | None = None
    approvals_enabled: bool | None = None
    limits: dict[str, Any] | None = None
    pricing: dict[str, dict[str, float]] | None = None
    audit_retention_days: int | None = Field(None, ge=7, le=3650)
    public_base_url: str | None = Field(None, max_length=300)


# --- knowledge bases ---------------------------------------------------------------


class EmbeddingConfig(BaseModel):
    provider: str
    model: str
    credential_id: str | None = None


class ContextualConfig(BaseModel):
    enabled: bool = False
    provider: str | None = None
    model: str | None = None
    credential_id: str | None = None


class ChunkingConfig(BaseModel):
    size: int = Field(1500, ge=200, le=8000)
    overlap: int = Field(200, ge=0, le=2000)


class KnowledgeBaseIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    kind: Literal["documents", "vector", "memory"]
    embedding: EmbeddingConfig | None = None
    chunking: ChunkingConfig = ChunkingConfig()
    contextual: ContextualConfig = ContextualConfig()


class KnowledgeBaseOut(BaseModel):
    id: str
    name: str
    description: str
    kind: str
    embedding: dict[str, Any]
    chunking: dict[str, Any]
    contextual: dict[str, Any]
    created_at: datetime
    updated_at: datetime
    documents: int = 0
    documents_by_status: dict[str, int] = {}
    chunks: int = 0
    # Documents/memories indexed with other settings (embedding model, chunking…) – need a reindex.
    stale: int = 0
    size_bytes: int = 0
    room_ids: list[str] = []


class KBDocumentOut(ORM):
    id: str
    kb_id: str
    filename: str
    mime: str
    size: int
    status: str
    progress: float
    error: str | None
    chunk_count: int
    created_at: datetime
    pages: int | None = None
    chars: int = 0
    stale: bool = False
    source_id: str | None = None
    source_key: str | None = None


class KBSourceIn(BaseModel):
    kind: str
    name: str = Field("", max_length=200)
    config: dict[str, Any] = Field(default_factory=dict)
    interval_minutes: int | None = Field(None, ge=0, le=60 * 24 * 31)
    enabled: bool = True
    # Google OAuth client secret: None keeps the stored one.
    client_secret: str | None = Field(None, max_length=500)


class SearchIn(BaseModel):
    query: str = Field(min_length=1, max_length=4000)
    top_k: int = Field(8, ge=1, le=50)


class MemoryIn(BaseModel):
    content: str = Field(min_length=1, max_length=20000)
    tags: list[str] = []


# --- MCP servers ------------------------------------------------------------------------


class McpToolOverride(BaseModel):
    enabled: bool = True
    require_approval: bool | None = None  # None = server default


class McpServerIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = ""
    transport: Literal["stdio", "http"]
    command: str = ""
    args: list[str] = []
    url: str = ""
    # Values of null keep what is stored (the UI never receives secret values).
    env: dict[str, str | None] = {}
    headers: dict[str, str | None] = {}
    enabled: bool = True
    approval_default: bool = True
    tool_overrides: dict[str, McpToolOverride] = {}
    timeout_s: int = Field(120, ge=5, le=3600)


class McpServerOut(BaseModel):
    id: str
    name: str
    description: str
    transport: str
    command: str
    args: list[str]
    url: str
    env_keys: list[str]
    header_keys: list[str]
    enabled: bool
    approval_default: bool
    tool_overrides: dict[str, Any]
    tools: list[dict[str, Any]]
    tools_refreshed_at: datetime | None
    last_error: str | None
    timeout_s: int
    connected: bool
    tool_prefix: str
    agent_ids: list[str]
    created_at: datetime
    updated_at: datetime


class McpCallIn(BaseModel):
    tool: str
    arguments: dict[str, Any] = {}
