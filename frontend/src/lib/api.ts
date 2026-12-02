import { withBase } from "./building";
// Typed client for the backend REST API.

export type ParamSpec = {
  key: string;
  type: "select" | "number" | "boolean" | "text";
  default: unknown;
  options: string[] | null;
  min: number | null;
  max: number | null;
};

export type I18nText = { cs: string; en: string };

export type ProviderInfo = {
  id: string;
  label: string;
  models: string[];
  needs_api_key: boolean;
  needs_base_url: boolean;
  params: ParamSpec[];
};

export type ToolInfo = {
  name: string;
  description: string;
  parameters: {
    properties?: Record<
      string,
      { type?: string; description?: string; enum?: unknown[] }
    >;
    required?: string[];
  };
  requires_approval_default: boolean;
  label: I18nText;
  /** A tool made on the Custom tools page (name = "custom:<id>"). */
  custom?: boolean;
};

export type StrategyInfo = {
  id: string;
  label: I18nText;
  description: I18nText;
  options: ParamSpec[];
  uses_lead: boolean;
};

export type EmbedderInfo = {
  id: string;
  label: string;
  models: string[];
  needs_api_key: boolean;
  needs_base_url: boolean;
};

export type Meta = {
  default_model: { provider: string; model: string };
  providers: ProviderInfo[];
  embedders: EmbedderInfo[];
  tools: ToolInfo[];
  strategies: StrategyInfo[];
};

export type Credential = {
  id: string;
  /** null = global key (knowledge bases, fallback for rooms without their own key) */
  room_id: string | null;
  label: string;
  provider: string;
  base_url: string | null;
  hint: string;
  is_default: boolean;
  created_at: string;
};

export type AgentTool = {
  name: string;
  require_approval: boolean | null;
  /** This agent's wording of the tool for the model (null = the tool's own). */
  description?: string | null;
  param_descriptions?: Record<string, string> | null;
};

/** MCP server assigned to an agent; tools = null means all of them (also ones added later). */
export type AgentMcp = { server_id: string; tools: string[] | null };

/** API or database an agent may use; tools = null means all enabled operations. */
export type AgentConnector = { connector_id: string; tools: string[] | null };

export type AgentInput = {
  name: string;
  description: string;
  system_prompt: string;
  provider: string;
  model: string;
  credential_id: string | null;
  params: Record<string, unknown>;
  tools: AgentTool[];
  mcp: AgentMcp[];
  connectors?: AgentConnector[];
  /** Prompt library: the agent's kinds (category ids) and its prompts. */
  prompt_categories?: string[];
  prompts?: string[];
  /** Skills (ids) the agent may load with use_skill. */
  skills?: string[];
  /** Optional cheaper model for simple steps and stronger fallback model. */
  routing?: AgentRouting;
  max_steps: number;
  color: string;
};

export type ModelChoice = {
  provider: string;
  model: string;
  credential_id?: string | null;
};
export type StrongChoice = ModelChoice & {
  tool_errors: number;
  steps_ratio: number;
  on_review: boolean;
};
export type AgentRouting = {
  cheap?: ModelChoice | null;
  strong?: StrongChoice | null;
};

export type Agent = AgentInput & {
  id: string;
  room_id: string;
  position: number;
  version?: number;
  is_lead: boolean;
  created_at: string;
  updated_at: string;
};

/** Short agent info included with every room. */
export type RoomAgent = {
  id: string;
  name: string;
  description: string;
  color: string;
  provider: string;
  model: string;
  is_lead: boolean;
};

export type RoomInput = {
  name: string;
  description: string;
  strategy: string;
  config: Record<string, unknown>;
  limits: { max_cost_usd?: number | null; max_tokens?: number | null };
  approvals_enabled: boolean;
  kb_ids: string[];
  /** Parent in the room hierarchy (its agents may delegate here via delegate_to_room). */
  parent_room_id?: string | null;
  /** The floor (group of rooms) it is shown on. */
  floor_id?: string | null;
};

export type Floor = {
  id: string;
  name: string;
  position: number;
  rooms: number;
  /** Monthly budget of all the floor's rooms together (USD). */
  budget_usd: number | null;
  spent_month_usd?: number;
  created_at: string;
};

export type Room = RoomInput & {
  id: string;
  /** Archived: kept, but takes no runs and is listed under Archive. */
  archived_at?: string | null;
  /** The room's manager (always present, cannot be deleted). */
  lead_agent_id: string | null;
  agents: RoomAgent[];
  /** Your access: view | use (run, own conversations) | edit. */
  my_level?: "view" | "use" | "edit" | null;
  /** Model for new agents: the best provider with a key in this room or a global key. */
  default_model: { provider: string; model: string };
  created_at: string;
  updated_at: string;
};

export type ReviewConfig = {
  enabled?: boolean;
  critic_agent_id?: string | null;
  min_rounds?: number;
  max_rounds?: number;
};

export type Conversation = {
  id: string;
  room_id: string;
  title: string;
  created_at: string;
  updated_at: string;
  archived_at?: string | null;
};

export type AttachmentRef = {
  path: string;
  name: string;
  mime: string;
  size: number;
};

export type ChatMessage = {
  id: string;
  run_id: string | null;
  role: "user" | "assistant";
  content: string;
  agent_id: string | null;
  attachments: AttachmentRef[];
  created_at: string;
};

export type RunStatus =
  "running" | "completed" | "failed" | "cancelled" | "limit_reached";

export type Run = {
  id: string;
  conversation_id: string;
  room_id: string;
  status: RunStatus;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
  error: string | null;
  files: RunFile[];
  parent_run_id?: string | null;
  trigger?: {
    kind: "schedule" | "manual" | "webhook" | "subroom";
    name: string;
    room_id?: string;
  } | null;
  rating?: number | null;
  rating_comment?: string;
  rerun_of?: string | null;
  /** Structured answer when the room has an output schema. */
  output?: unknown;
  agent_versions?: Record<string, number> | null;
  started_at: string;
  finished_at: string | null;
  active?: boolean;
};

export type RunFile = { path: string; size: number };

export type FilePreview = {
  path: string;
  name: string;
  size: number;
  kind: "image" | "pdf" | "markdown" | "html" | "table" | "text" | "binary";
  content?: string;
  sheets?: { name: string; rows: string[][] }[];
  truncated?: boolean;
  error?: string;
};

export type RunEvent = {
  seq: number;
  type: string;
  run_id: string;
  agent_id: string | null;
  agent_name: string | null;
  ts: string;
  data: Record<string, any>;
};

export type Limits = {
  max_cost_usd_per_run: number | null;
  max_tokens_per_run: number | null;
  monthly_cost_usd: number | null;
  monthly_tokens: number | null;
};

export type Price = {
  input: number;
  output: number;
  cache_read?: number;
  cache_write?: number;
};

export type Settings = {
  language: "cs" | "en";
  approvals_enabled: boolean;
  limits: Limits;
  pricing: Record<string, Price>;
  default_pricing: Record<string, Price>;
  audit_retention_days: number;
  public_base_url: string;
};

type Spend = { calls: number; tokens: number; cost_usd: number };
export type UsageBreakdown = {
  by_agent: (Spend & {
    agent_id: string | null;
    agent_name: string;
    room_id: string;
    room_name: string;
  })[];
  by_model: (Spend & { provider: string; model: string })[];
  by_role: (Spend & { role: "main" | "cheap" | "strong" | "tool" })[];
};

export type Usage = UsageBreakdown & {
  month: { cost_usd: number; tokens: number };
  limits: Limits;
  rooms: {
    room_id: string;
    name: string;
    runs: number;
    cost_usd: number;
    tokens: number;
  }[];
  recent_runs: Run[];
};

export type KBKind = "documents" | "vector" | "memory";

export type ModelRef = {
  provider: string;
  model: string;
  credential_id: string | null;
};

export type KnowledgeBaseInput = {
  name: string;
  description: string;
  kind: KBKind;
  embedding: ModelRef | null;
  chunking: { size: number; overlap: number };
  contextual: {
    enabled: boolean;
    provider: string | null;
    model: string | null;
    credential_id: string | null;
  };
};

export type KnowledgeBase = Omit<
  KnowledgeBaseInput,
  "embedding" | "chunking" | "contextual"
> & {
  id: string;
  // Stored settings may be partial (e.g. a memory base has no chunking).
  embedding: Partial<ModelRef>;
  chunking: Partial<KnowledgeBaseInput["chunking"]>;
  contextual: Partial<KnowledgeBaseInput["contextual"]>;
  created_at: string;
  updated_at: string;
  documents: number;
  documents_by_status: Record<string, number>;
  chunks: number;
  stale: number;
  size_bytes: number;
  room_ids: string[];
};

export type KBDocument = {
  id: string;
  kb_id: string;
  filename: string;
  mime: string;
  size: number;
  status: "pending" | "processing" | "ready" | "error";
  progress: number;
  error: string | null;
  chunk_count: number;
  created_at: string;
  pages: number | null;
  chars: number;
  stale: boolean;
  source_id: string | null;
  source_key: string | null;
};

type SandboxHealth = {
  ok: boolean;
  error?: string;
  languages?: string[];
  network?: boolean;
} | null;
export type SandboxStatus = {
  configured: boolean;
  sandbox: SandboxHealth;
  network_sandbox: SandboxHealth;
};

export type BackupInfo = {
  name: string;
  size: number;
  created_at: string | null;
  created_by: string;
  kind: "manual" | "auto" | "pre-restore" | "uploaded" | string;
  has_key: boolean;
  same_key: boolean;
  include_workspaces: boolean;
  counts: Record<string, number>;
  revision: string | null;
};
export type BackupAuto = {
  enabled: boolean;
  hour: number;
  keep: number;
  include_workspaces: boolean;
  timezone: string;
};

export type TaskStatus = "backlog" | "in_progress" | "review" | "done";
export type TaskPriority = "low" | "normal" | "high" | "urgent";
export type BoardTask = {
  id: string;
  room_id: string;
  room_name: string;
  title: string;
  description: string;
  status: TaskStatus;
  priority: TaskPriority;
  labels: string[];
  due_date: string | null;
  /** Earlier due dates (postponements), oldest first. */
  due_history: DueChange[];
  position: number;
  needs_review: boolean;
  created_by: string | null;
  created_by_name: string;
  worked_by: string | null;
  source: string;
  /** The task template it was created from, with the form values. */
  template?: {
    id: string;
    name: string;
    values: Record<string, string>;
  } | null;
  conversation_id: string | null;
  run_id: string | null;
  result: string;
  created_at: string;
  updated_at: string;
  started_at: string | null;
  done_at: string | null;
  checklist: ChecklistItem[];
  /** Ids of tasks (any room) that must be done first. */
  depends_on: string[];
  recurrence: TaskRecurrence | null;
  series_id: string | null;
  /** Some dependency is not done yet. */
  blocked?: boolean;
  dependencies?: TaskRef[];
};
export type ChecklistItem = {
  id?: string;
  text: string;
  done: boolean;
  by?: string | null;
  at?: string | null;
};
export type TaskRecurrence = {
  freq: "daily" | "weekly" | "monthly" | "yearly";
  interval: number;
  until?: string | null;
  next_id?: string;
};
/** A task in a dependency list; tasks of rooms you cannot see show only their status. */
export type TaskRef = {
  id: string;
  title: string | null;
  status: TaskStatus;
  room_id?: string;
  room_name?: string;
  hidden?: boolean;
};
export type TaskComment = {
  id: number;
  kind: "user" | "agent" | "system";
  author: string;
  text: string;
  created_at: string;
};
export type DueChange = {
  due_date: string;
  at: string;
  by: string;
  by_name: string;
  reason: string;
};
export type TaskDetail = BoardTask & {
  comments: TaskComment[];
  can_change: boolean;
  can_run: boolean;
  can_remove_due_history: boolean;
  dependents: TaskRef[];
};
export type TaskInput = Pick<
  BoardTask,
  | "room_id"
  | "title"
  | "description"
  | "status"
  | "priority"
  | "labels"
  | "due_date"
  | "needs_review"
> & {
  due_history?: DueChange[];
  checklist?: ChecklistItem[];
  depends_on?: string[];
  recurrence?: TaskRecurrence | null;
};
export type TaskFilters = Partial<
  Record<"room_id" | "created_by" | "priority" | "label" | "q", string>
> & {
  include_done?: boolean;
};

export type PendingItem = {
  kind: "approval" | "question";
  id: string;
  agent: string;
  agent_id?: string;
  tool?: string;
  arguments?: Record<string, unknown>;
  question?: string;
  options?: string[];
  at: number;
  run_id: string;
  conversation_id: string;
  conversation_title: string;
  room_id: string;
  room_name: string;
};
export type ApprovalRule = {
  id: string;
  tool: string;
  agent_id: string | null;
  agent_name: string | null;
  created_by: string | null;
  created_by_name: string | null;
  created_at: string;
};
export type RoomApprovalRules = {
  room_id: string;
  room_name: string;
  can_edit: boolean;
  rules: ApprovalRule[];
};
export type PendingReview = {
  kind: "review";
  id: string;
  title: string;
  result: string;
  room_id: string;
  room_name: string;
  conversation_id: string | null;
  updated_at: string;
};

export type SearchResults = {
  query: string;
  total: number;
  results: {
    conversations?: {
      conversation_id: string;
      title: string;
      room_id: string;
      room_name: string;
      role: string;
      snippet: string;
      at: string;
    }[];
    tasks?: {
      task_id: string;
      title: string;
      status: TaskStatus;
      room_id: string;
      room_name: string;
      snippet: string;
    }[];
    rooms?: {
      room_id: string;
      agent_id?: string;
      name: string;
      room_name?: string;
      kind: "room" | "agent";
      snippet: string;
    }[];
    files?: {
      room_id: string;
      room_name: string;
      path: string;
      snippet: string;
    }[];
    knowledge?: {
      kb_id: string;
      kb_name: string;
      document_id: string | null;
      title: string;
      kind: "document" | "memory";
      snippet: string;
    }[];
    mcp?: { id: string; name: string; snippet: string }[];
    connectors?: { id: string; name: string; kind: string; snippet: string }[];
    keys?: {
      id: string;
      label: string;
      provider: string;
      room_id: string | null;
      room_name: string;
      snippet: string;
    }[];
    users?: {
      id: string;
      username: string;
      display_name: string;
      snippet: string;
    }[];
    roles?: { id: string; name: string; snippet: string }[];
    activity?: {
      id: number;
      at: string;
      label: { cs: string; en: string };
      username: string;
      target_name: string;
      room_id: string | null;
      snippet: string;
    }[];
  };
};

export type RecordTable = {
  name: string;
  count: number;
  updated_at: string | null;
  statuses: Record<string, number>;
};

export type RoomRecord = {
  id: number;
  table: string;
  number: number;
  key: string;
  status: string;
  data: Record<string, unknown>;
  run_id: string | null;
  created_at: string;
  updated_at: string;
};

export type ConnectorOperation = {
  id: string;
  method: string;
  path: string;
  summary: string;
  write: boolean;
  enabled: boolean;
  approval: boolean;
  tool: string;
  parameters: {
    properties?: Record<string, { type?: string; description?: string }>;
    required?: string[];
  };
};
export type Connector = {
  id: string;
  name: string;
  description: string;
  kind: "openapi" | "database" | "email";
  config: Record<string, unknown>;
  enabled: boolean;
  allow_private: boolean;
  has_secret: boolean;
  secret_username: string;
  last_error: string | null;
  created_at: string;
  updated_at: string;
  used_by: { agent_id: string; agent: string; room_id: string }[];
  title?: string;
  operation_count?: number;
  operations?: ConnectorOperation[];
};
export type ConnectorInput = {
  name: string;
  description: string;
  kind: "openapi" | "database" | "email";
  config: Record<string, unknown>;
  enabled: boolean;
  spec_text?: string | null;
  secret?: Record<string, string> | null;
};

export type ChannelKind = "slack" | "teams" | "discord";
export type ChannelGuard = {
  max_message_chars: number;
  per_user_per_hour: number;
  per_channel_per_hour: number;
  daily_budget_usd: number | null;
  max_cost_per_run_usd: number | null;
  tools: "all" | "safe" | "none";
  injection: "off" | "flag" | "block";
  allowed_user_ids: string[];
  approvals: "owner" | "editors";
};
export type ChannelSummary = {
  enabled: boolean;
  time: string;
  timezone: string;
  weekdays_only?: boolean;
};
export type ChatChannel = {
  id: string;
  room_id: string;
  kind: ChannelKind;
  name: string;
  config: Record<string, string>;
  summary: ChannelSummary;
  teams_target_set: boolean;
  secrets_set: Record<string, boolean>;
  guard: ChannelGuard;
  enabled: boolean;
  endpoint: string;
  last_event_at: string | null;
  last_error: string | null;
  last_message_at: string | null;
  created_at: string;
};
export type ChatChannelInput = {
  kind: ChannelKind;
  name: string;
  config: Record<string, string>;
  secret: Record<string, string> | null;
  guard: Partial<ChannelGuard>;
  enabled: boolean;
  summary: ChannelSummary;
};
export type ChannelLogRow = {
  at: string;
  outcome: string;
  reason: string;
  preview: string;
  run_id: string | null;
};
export type ChatAccount = {
  id: number;
  kind: ChannelKind;
  team_id: string;
  display_name: string;
  created_at: string;
};

export type AuditEntry = {
  id: number;
  at: string;
  user_id: string | null;
  username: string;
  source:
    | "ui"
    | "api"
    | "channel"
    | "schedule"
    | "webhook"
    | "agent"
    | "system"
    | string;
  source_detail: string;
  action: string;
  label: { cs: string; en: string };
  status: number | null;
  ok: boolean;
  target_type: string;
  target_id: string;
  target_name: string;
  room_id: string | null;
  ip: string;
  details: Record<string, unknown>;
};
export type AuditFilters = Partial<
  Record<
    "user_id" | "source" | "action" | "room_id" | "since" | "until" | "q",
    string
  >
>;

export type KBSourceKind = "folder" | "web" | "rss" | "gdrive";

export type KBSource = {
  id: string;
  kb_id: string;
  kind: KBSourceKind;
  name: string;
  config: Record<string, unknown>;
  interval_minutes: number | null;
  enabled: boolean;
  status: "idle" | "syncing" | "ok" | "error";
  last_error: string | null;
  stats: Partial<
    Record<
      "items" | "added" | "updated" | "unchanged" | "removed" | "failed",
      number
    >
  >;
  last_sync_at: string | null;
  next_sync_at: string | null;
  created_at: string;
  documents: number;
  has_client_secret: boolean;
  connected: boolean;
};

export type KBSourceInput = {
  kind: KBSourceKind;
  name: string;
  config: Record<string, unknown>;
  interval_minutes: number | null;
  enabled: boolean;
  client_secret?: string | null;
};

export type SearchHit = {
  chunk_id: number;
  kb_id: string;
  kb_name: string;
  document_id: string | null;
  filename: string | null;
  text: string;
  context: string;
  meta: { page?: number; heading?: string; agent?: string; tags?: string[] };
  score: number;
  sources: string[];
  created_at: string;
};

export type Memory = {
  id: number;
  content: string;
  meta: { agent?: string | null; tags?: string[]; run_id?: string };
  created_at: string;
  updated_at: string;
};

export type UploadResult = {
  filename: string;
  status: "queued" | "duplicate" | "rejected";
  error?: string;
};

export type McpTransport = "stdio" | "http";

export type McpToolInfo = {
  name: string;
  title: string;
  description: string;
  input_schema: Record<string, any>;
  model_name: string;
};

export type McpOverride = {
  enabled: boolean;
  require_approval: boolean | null;
};

export type McpServerInput = {
  name: string;
  description: string;
  transport: McpTransport;
  command: string;
  args: string[];
  url: string;
  // null = keep the stored (hidden) value
  env: Record<string, string | null>;
  headers: Record<string, string | null>;
  enabled: boolean;
  approval_default: boolean;
  tool_overrides: Record<string, McpOverride>;
  timeout_s: number;
};

export type McpServer = Omit<McpServerInput, "env" | "headers"> & {
  id: string;
  env_keys: string[];
  header_keys: string[];
  tools: McpToolInfo[];
  tools_refreshed_at: string | null;
  last_error: string | null;
  connected: boolean;
  tool_prefix: string;
  agent_ids: string[];
  created_at: string;
  updated_at: string;
};

export type McpPreset = {
  id: string;
  name: string;
  label: string;
  description: I18nText;
  transport: McpTransport;
  command?: string;
  args?: string[];
  url?: string;
  headers?: Record<string, string>;
};

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

export type CompanyValue =
  string | number | string[] | Record<string, string | number>[];
export type CompanyColumn = {
  id: string;
  label: string;
  type?: string;
  hint?: string;
};
export type CompanyField = {
  id: string;
  label: string;
  type: "text" | "longtext" | "number" | "list" | "table";
  hint?: string;
  columns?: CompanyColumn[];
};
export type CompanySection = {
  id: string;
  label: string;
  fields: CompanyField[];
};
export type CompanyProfileInfo = {
  schema: CompanySection[];
  profile: Record<string, Record<string, CompanyValue>>;
  summary: string;
};

export type Proposal = {
  id: string;
  room_id: string;
  room_name: string;
  run_id: string | null;
  agent_name: string;
  kind: string;
  title: string;
  payload: Record<string, unknown>;
  sources: { title: string; url: string }[];
  record: { table?: string; key?: string };
  status: "pending" | "approved" | "rejected" | "sent" | "failed";
  edited: boolean;
  note: string;
  result: string;
  decided_at: string | null;
  created_at: string;
};
export type ProposalList = {
  items: Proposal[];
  counts: Record<string, number>;
  daily_limit: number;
  sent_today: number;
};

async function request<T>(
  method: string,
  path: string,
  body?: unknown,
): Promise<T> {
  const isForm = body instanceof FormData;
  const res = await fetch(withBase(path), {
    method,
    credentials: "same-origin",
    headers:
      body !== undefined && !isForm
        ? { "Content-Type": "application/json" }
        : undefined,
    body: body === undefined ? undefined : isForm ? body : JSON.stringify(body),
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const data = await res.json();
      detail =
        typeof data.detail === "string"
          ? data.detail
          : JSON.stringify(data.detail);
    } catch {
      /* not JSON */
    }
    if (res.status === 401 && path !== "/api/auth/login") {
      window.dispatchEvent(new CustomEvent("auth:required"));
    }
    throw new ApiError(res.status, detail);
  }
  if (res.status === 204) return undefined as T;
  return res.json();
}

const get = <T>(p: string) => request<T>("GET", p);
const post = <T>(p: string, b?: unknown) => request<T>("POST", p, b ?? {});
const put = <T>(p: string, b: unknown) => request<T>("PUT", p, b);
const patch = <T>(p: string, b: unknown) => request<T>("PATCH", p, b);
const del = (p: string) => request<void>("DELETE", p);

export type Level = "view" | "use" | "edit";
export type Area =
  | "rooms"
  | "skills"
  | "knowledge"
  | "mcp"
  | "credentials"
  | "templates"
  | "usage"
  | "settings"
  | "users"
  | "roles"
  | "audit"
  | "connectors"
  | "user_tokens"
  | "prompts"
  | "custom_tools";
export type Rule = {
  area: Area;
  scope: "all" | "selected";
  ids: string[];
  level: Level;
};
export type AreaInfo = {
  area: Area;
  levels: Level[];
  itemized: boolean;
  label: { cs: string; en: string };
};
export type UserLimits = {
  monthly_cost_usd?: number | null;
  monthly_tokens?: number | null;
};

export type PromptCategory = {
  id: string;
  name: string;
  description: string;
  universal: boolean;
  position: number;
  prompts: number;
};
export type PromptSnippet = {
  id: string;
  category_id: string;
  name: string;
  description: string;
  content: string;
  version: number;
  updated_at: string;
  used_by: { agent_id: string; agent: string; room_id: string; room: string }[];
};
export type PromptLibrary = {
  categories: PromptCategory[];
  prompts: PromptSnippet[];
  can_edit: boolean;
};
export type PromptSnippetInput = Pick<
  PromptSnippet,
  "category_id" | "name" | "description" | "content"
>;

export type BuildingInfo = {
  id: string;
  slug: string;
  name: string;
  kind: "regular" | "training";
  status: "active" | "archived";
  trusted: boolean;
  prefix: string;
  expires_at: string | null;
};
export type Membership = BuildingInfo & {
  role: string;
  is_admin: boolean;
  via_alpha: boolean;
};
export type AccountInfo = {
  id: string;
  username: string;
  display_name: string;
  language: "cs" | "en";
  theme?: string;
  is_alpha: boolean;
  must_change_password: boolean;
  buildings: Membership[];
};
export type AuthStatus = {
  setup_required: boolean;
  authenticated: boolean;
  user: CurrentUser | null;
  account: AccountInfo | null;
  building: BuildingInfo;
  language: "cs" | "en" | null;
};

export type CurrentUser = {
  id: string;
  username: string;
  display_name: string;
  language: "cs" | "en";
  must_change_password: boolean;
  role: { id: string; name: string; is_admin: boolean; chat_only?: boolean };
  is_admin: boolean;
  /** An end user of the simple chat (/chat) only: the designer is hidden and its API refused. */
  chat_only?: boolean;
  /** The alpha administrator (manages buildings). */
  is_alpha?: boolean;
  rules: Rule[];
  building?: BuildingInfo;
};

export type AlphaBuilding = BuildingInfo & {
  description: string;
  limits: {
    max_users?: number;
    max_rooms?: number;
    monthly_cost_usd?: number;
    max_storage_mb?: number;
  };
  owner_account_id: string | null;
  created_at: string;
  is_main: boolean;
  stats?: {
    users: number;
    rooms: number;
    month_cost_usd: number;
    storage_mb: number;
  };
};
export type AlphaBuildingInput = {
  name: string;
  slug?: string;
  description: string;
  trusted: boolean;
  status: "active" | "archived";
  limits: AlphaBuilding["limits"];
  admin_account_id?: string | null;
};
export type AlphaAccount = {
  id: string;
  username: string;
  display_name: string;
  active: boolean;
  is_alpha: boolean;
  must_change_password: boolean;
  created_at: string;
  last_login_at: string | null;
  buildings: { id: string; name: string; role: string; via_alpha: boolean }[];
};
export type AlphaAccountInput = {
  username: string;
  display_name: string;
  password?: string | null;
  language: string;
  is_alpha: boolean;
  active: boolean;
};
export type AlphaMember = {
  id: string;
  username: string;
  display_name: string;
  role: string;
  role_id: string;
  is_admin: boolean;
  active: boolean;
  via_alpha: boolean;
};
export type AlphaAuditEntry = {
  id: number;
  at: string;
  username: string;
  action: string;
  building_id: string | null;
  building: string;
  target: string;
  details: Record<string, unknown>;
};

export type UserRow = CurrentUser & {
  active: boolean;
  limits: UserLimits;
  created_at: string;
  last_login_at: string | null;
};

export type UserInput = {
  username: string;
  display_name: string;
  role_id: string;
  active: boolean;
  language: "cs" | "en";
  limits: UserLimits;
  password?: string | null;
};

export type RoleRow = {
  id: string;
  name: string;
  description: string;
  is_admin: boolean;
  builtin: boolean;
  /** Its users get only the simple chat (/chat). */
  chat_only: boolean;
  rules: Rule[];
  limits: UserLimits;
  users: number;
};

export type RoleInput = {
  name: string;
  description: string;
  rules: Rule[];
  limits: UserLimits;
  chat_only?: boolean;
};

type DashRun = {
  id: string;
  room_id: string;
  room_name: string;
  conversation_id: string;
  conversation_title: string;
  status: string;
  error: string;
  cost_usd: number;
  started_at: string;
  finished_at: string | null;
  waiting?: boolean;
};
type DashTask = {
  id: string;
  title: string;
  status: TaskStatus;
  priority: TaskPriority;
  due_date: string | null;
  room_id: string;
  room_name: string;
};
export type Dashboard = {
  running: DashRun[];
  failed: DashRun[];
  overdue: DashTask[];
  due_soon: DashTask[];
  review: DashTask[];
  recent: {
    id: string;
    title: string;
    room_id: string;
    room_name: string;
    updated_at: string;
  }[];
  spend: {
    scope: "app" | "me";
    today_usd: number;
    month_usd: number;
    month_limit_usd: number | null;
  };
  counts: { rooms: number; open_tasks: number };
};

export type ApiTokenRow = {
  id: string;
  name: string;
  hint: string;
  created_at: string;
  expires_at: string | null;
  last_used_at: string | null;
  /** Set when someone else created it for the user. */
  created_by?: string | null;
  created_by_name?: string;
  status: "active" | "expired" | "revoked";
  /** Expired early by hand (the key stays listed for the record). */
  revoked_at?: string | null;
  revoked_by_name?: string;
};

export type RoomTemplate = {
  id: string;
  name: string;
  description: string;
  builtin: boolean;
  strategy: string | null;
  agents: { name: string; color: string; lead: boolean }[];
  review: boolean;
  /** Saved templates only. */
  version?: number;
  updated_at?: string;
};

export type SkillInfo = {
  id: string;
  name: string;
  description: string;
  enabled: boolean;
  version: number;
  source: {
    kind?: string;
    url?: string;
    author?: string;
    license?: string;
    path?: string;
    file?: string;
  };
  user_invoked: boolean;
  files: string[];
  used_by: { agents: string[]; rooms: string[] };
  created_by_name: string | null;
  updated_at: string;
  can_edit: boolean;
};
export type SkillDetail = SkillInfo & {
  body: string;
  file_contents: Record<string, string>;
  meta: Record<string, unknown>;
};
export type SkillInput = {
  name: string;
  description: string;
  body: string;
  files?: Record<string, string>;
  enabled: boolean;
  user_invoked: boolean;
};
export type SkillCandidate = {
  name: string;
  description: string;
  path: string;
  files: string[];
  user_invoked: boolean;
  installed: boolean;
  changed: boolean;
};

export type CatalogKind = "template" | "prompt" | "custom_tool";
export type CatalogItem = {
  id: string;
  kind: CatalogKind;
  name: string;
  description: string;
  version: number;
  source_building_name: string;
  published_by_name: string;
  updated_at: string;
  can_install: boolean;
  can_remove: boolean;
  summary: {
    strategy?: string | null;
    agents?: string[];
    category?: string;
    tool_kind?: string;
    secret_names?: string[];
  };
};

/** Versions of something kept in history (room settings, custom tool, template). */
function versionApi(base: string) {
  return {
    list: () => get<AgentVersionRow[]>(`${base}/versions`),
    get: (v: number) => get<AgentVersionDetail>(`${base}/versions/${v}`),
    restore: (v: number) => post<unknown>(`${base}/versions/${v}/restore`),
  };
}

export type ScheduleTrigger =
  | { type: "interval"; minutes: number }
  | { type: "daily"; time: string }
  | { type: "weekly"; days: number[]; time: string }
  | { type: "monthly"; day: number; time: string }
  | { type: "manual" };

export type ScheduleInput = {
  name: string;
  prompt: string;
  enabled: boolean;
  trigger: ScheduleTrigger;
  timezone: string;
  conversation_mode: "new" | "ongoing";
  auto_approve: boolean;
};

export type Schedule = ScheduleInput & {
  id: string;
  room_id: string;
  conversation_id: string | null;
  webhook: boolean;
  webhook_hint: string;
  next_run_at: string | null;
  last_run_at: string | null;
  last_run_id: string | null;
  last_status: string;
  created_at: string;
};

export type CompareItem = UsageBreakdown & {
  run: Run;
  room: { id: string; name: string; strategy: string } | null;
  question: string;
  answer: string;
  author_name: string | null;
  duration_s: number | null;
};

export type WebhookEvent =
  "run_finished" | "approval_required" | "question_asked";
export type WebhookRow = {
  id: string;
  room_id: string;
  name: string;
  url: string;
  events: WebhookEvent[];
  enabled: boolean;
  last_status: string;
  last_sent_at: string | null;
  secret_hint: string;
  secret?: string;
};
export type WebhookInput = {
  name: string;
  url: string;
  events: WebhookEvent[];
  enabled: boolean;
};

export type AgentVersionRow = {
  version: number;
  created_at: string;
  user: string | null;
  note: string;
  changed: string[];
};
export type AgentVersionDetail = {
  version: number;
  created_at: string;
  snapshot: Record<string, unknown>;
  previous: Record<string, unknown> | null;
  previous_version: number | null;
};

export type EvalCheck = {
  type:
    | "contains"
    | "not_contains"
    | "regex"
    | "json_schema"
    | "max_cost_usd"
    | "max_tokens"
    | "status";
  value: unknown;
};
export type EvalCase = {
  id?: string;
  name: string;
  input: string;
  expected: string;
  criteria: string;
  checks: EvalCheck[];
};
export type EvalSummary = {
  cases: number;
  done: number;
  passed: number;
  failed: number;
  errors: number;
  avg_score: number | null;
  cost_usd: number;
};
export type EvalRunRow = {
  id: string;
  set_id: string;
  room_id: string;
  status: "running" | "completed" | "failed" | "cancelled";
  auto_approve: boolean;
  summary: EvalSummary;
  agent_versions: Record<string, number> | null;
  error: string | null;
  user: string | null;
  started_at: string;
  finished_at: string | null;
};
export type EvalResultRow = {
  id: number;
  case_id: string | null;
  case_name: string;
  position: number;
  status: "pending" | "running" | "done" | "error";
  passed: boolean | null;
  score: number | null;
  checks: { type: string; passed: boolean; detail: string }[];
  feedback: string;
  answer: string;
  run_id: string | null;
  conversation_id: string | null;
  cost_usd: number;
  duration_s: number | null;
};
export type EvalSetInput = {
  name: string;
  description: string;
  judge: { provider?: string; model?: string; credential_id?: string | null };
  pass_score: number;
  cases: EvalCase[];
};
export type EvalSetRow = EvalSetInput & {
  id: string;
  room_id: string;
  case_count: number;
  last_run?: EvalRunRow | null;
};

export type CreatedRoom = { room: Room; warnings: string[] };

export const api = {
  webhooks: {
    list: (roomId: string) =>
      get<WebhookRow[]>(`/api/rooms/${roomId}/webhooks`),
    create: (roomId: string, b: WebhookInput) =>
      post<WebhookRow>(`/api/rooms/${roomId}/webhooks`, b),
    update: (id: string, b: WebhookInput) =>
      put<WebhookRow>(`/api/webhooks/${id}`, b),
    remove: (id: string) => del(`/api/webhooks/${id}`),
    test: (id: string) =>
      post<{ ok: boolean; status: string }>(`/api/webhooks/${id}/test`),
    regenerate: (id: string) => post<WebhookRow>(`/api/webhooks/${id}/secret`),
  },
  evals: {
    list: (roomId: string) => get<EvalSetRow[]>(`/api/rooms/${roomId}/evals`),
    create: (roomId: string, b: EvalSetInput) =>
      post<EvalSetRow>(`/api/rooms/${roomId}/evals`, b),
    get: (id: string) => get<EvalSetRow>(`/api/evals/${id}`),
    update: (id: string, b: EvalSetInput) =>
      put<EvalSetRow>(`/api/evals/${id}`, b),
    remove: (id: string) => del(`/api/evals/${id}`),
    start: (id: string, autoApprove: boolean) =>
      post<EvalRunRow>(`/api/evals/${id}/runs`, { auto_approve: autoApprove }),
    runs: (id: string) => get<EvalRunRow[]>(`/api/evals/${id}/runs`),
    run: (runId: string) =>
      get<EvalRunRow & { results: EvalResultRow[] }>(`/api/eval-runs/${runId}`),
    cancel: (runId: string) => post(`/api/eval-runs/${runId}/cancel`),
  },
  compare: (ids: string[]) =>
    get<CompareItem[]>(
      `/api/compare?ids=${ids.map(encodeURIComponent).join(",")}`,
    ),
  catalog: {
    list: () => get<CatalogItem[]>("/api/catalog"),
    get: (id: string) =>
      get<CatalogItem & { data: Record<string, unknown> }>(
        `/api/catalog/${id}`,
      ),
    publish: (kind: CatalogKind, sourceId: string) =>
      post<CatalogItem>("/api/catalog", { kind, source_id: sourceId }),
    remove: (id: string) => del(`/api/catalog/${id}`),
    install: (id: string) =>
      post<{
        kind: CatalogKind;
        id: string;
        name: string;
        secret_names?: string[];
      }>(`/api/catalog/${id}/install`),
  },
  history: {
    room: (id: string) => versionApi(`/api/rooms/${id}`),
    customTool: (id: string) => versionApi(`/api/custom-tools/${id}`),
    template: (id: string) => versionApi(`/api/templates/${id}`),
  },
  templates: {
    list: (lang: string) => get<RoomTemplate[]>(`/api/templates?lang=${lang}`),
    /** Rename, or save the team again from a room (a new version; the old one stays in the history). */
    update: (
      id: string,
      b: { name: string; description: string; room_id?: string | null },
    ) => put<RoomTemplate>(`/api/templates/${id}`, b),
    save: (roomId: string, name: string, description = "") =>
      post<RoomTemplate>("/api/templates", {
        room_id: roomId,
        name,
        description,
      }),
    remove: (id: string) => del(`/api/templates/${id}`),
    createRoom: (
      id: string,
      b: { lang: string; name?: string; parent_room_id?: string | null },
    ) => post<CreatedRoom>(`/api/templates/${id}/rooms`, b),
  },
  auth: {
    status: () => get<AuthStatus>("/api/auth/status"),
    setup: (b: {
      username: string;
      password: string;
      display_name: string;
      language: string;
    }) => post<{ user: CurrentUser }>("/api/auth/setup", b),
    login: (username: string, password: string) =>
      post<{ account: AccountInfo }>("/api/auth/login", { username, password }),
    logout: () => post("/api/auth/logout"),
    changePassword: (current: string, next: string) =>
      post("/api/auth/password", { current, new: next }),
    me: () => get<CurrentUser>("/api/auth/me"),
    updateMe: (b: { display_name?: string; language?: string }) =>
      patch<CurrentUser>("/api/auth/me", b),
    areas: () => get<AreaInfo[]>("/api/auth/areas"),
  },
  dashboard: () => get<Dashboard>("/api/dashboard"),
  prompts: {
    library: () => get<PromptLibrary>("/api/prompts"),
    createCategory: (b: {
      name: string;
      description: string;
      universal: boolean;
    }) => post<PromptCategory>("/api/prompts/categories", b),
    updateCategory: (
      id: string,
      b: { name: string; description: string; universal: boolean },
    ) => put<PromptCategory>(`/api/prompts/categories/${id}`, b),
    deleteCategory: (id: string) => del(`/api/prompts/categories/${id}`),
    create: (b: PromptSnippetInput) =>
      post<PromptSnippet>("/api/prompts/snippets", b),
    update: (id: string, b: PromptSnippetInput) =>
      put<PromptSnippet>(`/api/prompts/snippets/${id}`, b),
    remove: (id: string) => del(`/api/prompts/snippets/${id}`),
    versions: (id: string) =>
      get<
        {
          version: number;
          name: string;
          content: string;
          author: string;
          created_at: string;
        }[]
      >(`/api/prompts/snippets/${id}/versions`),
  },
  alpha: {
    overview: () =>
      get<{
        buildings: AlphaBuilding[];
        accounts: number;
        totals: { month_cost_usd: number; rooms: number };
      }>("/api/alpha/overview"),
    createBuilding: (b: AlphaBuildingInput) =>
      post<AlphaBuilding>("/api/alpha/buildings", b),
    updateBuilding: (id: string, b: AlphaBuildingInput) =>
      put<AlphaBuilding>(`/api/alpha/buildings/${id}`, b),
    deleteBuilding: (id: string, confirm: string) =>
      del(`/api/alpha/buildings/${id}?confirm=${encodeURIComponent(confirm)}`),
    members: (id: string) =>
      get<AlphaMember[]>(`/api/alpha/buildings/${id}/members`),
    addMember: (id: string, accountId: string, roleId = "admin") =>
      post<AlphaMember[]>(`/api/alpha/buildings/${id}/members`, {
        account_id: accountId,
        role_id: roleId,
      }),
    accounts: () => get<AlphaAccount[]>("/api/alpha/accounts"),
    createAccount: (b: AlphaAccountInput) =>
      post<{ id: string; username: string }>("/api/alpha/accounts", b),
    updateAccount: (id: string, b: AlphaAccountInput) =>
      put<AccountInfo>(`/api/alpha/accounts/${id}`, b),
    audit: () => get<AlphaAuditEntry[]>("/api/alpha/audit"),
  },
  users: {
    list: () => get<UserRow[]>("/api/users"),
    create: (b: UserInput) => post<UserRow>("/api/users", b),
    update: (id: string, b: UserInput) => put<UserRow>(`/api/users/${id}`, b),
    remove: (id: string) => del(`/api/users/${id}`),
    tokens: (id: string) => get<ApiTokenRow[]>(`/api/users/${id}/tokens`),
    revokeToken: (id: string, tokenId: string) =>
      del(`/api/users/${id}/tokens/${tokenId}`),
    expireToken: (id: string, tokenId: string) =>
      post<ApiTokenRow>(`/api/users/${id}/tokens/${tokenId}/expire`),
    /** An API key acting as that user (administrators, or the "API keys for other users" right). */
    createToken: (id: string, name: string, expires_at: string | null) =>
      post<ApiTokenRow & { token: string }>(`/api/users/${id}/tokens`, {
        name,
        expires_at,
      }),
  },
  roles: {
    list: () => get<RoleRow[]>("/api/roles"),
    create: (b: RoleInput) => post<RoleRow>("/api/roles", b),
    update: (id: string, b: RoleInput) => put<RoleRow>(`/api/roles/${id}`, b),
    remove: (id: string) => del(`/api/roles/${id}`),
  },
  tokens: {
    list: () => get<ApiTokenRow[]>("/api/me/tokens"),
    create: (name: string, expires_at: string | null) =>
      post<ApiTokenRow & { token: string }>("/api/me/tokens", {
        name,
        expires_at,
      }),
    remove: (id: string) => del(`/api/me/tokens/${id}`),
    expire: (id: string) => post<ApiTokenRow>(`/api/me/tokens/${id}/expire`),
  },
  meta: () => get<Meta>("/api/meta"),
  stats: (f: { days?: number; room_id?: string; floor_id?: string } = {}) => {
    const q = new URLSearchParams();
    for (const [k, v] of Object.entries(f))
      if (v !== undefined && v !== "") q.set(k, String(v));
    return get<StatsData>(`/api/stats?${q}`);
  },
  training: {
    me: () => get<TrainingStatus>("/api/training/me"),
    enter: () =>
      post<{ slug: string; prefix: string; status: TrainingStatus }>(
        "/api/training/enter",
      ),
    reset: () => post<{ slug: string; prefix: string }>("/api/training/reset"),
    here: () => get<TrainingHere>("/api/training/here"),
    viewAs: (roleId: string) =>
      post<TrainingHere>("/api/training/view-as", { role_id: roleId }),
    alpha: () =>
      get<{
        settings: { enabled: boolean; days: number };
        items: (TrainingStatus & AlphaTrainee)[];
      }>("/api/alpha/training"),
    alphaSettings: (b: { enabled: boolean; days: number }) =>
      put<{ enabled: boolean; days: number }>(
        "/api/alpha/training/settings",
        b,
      ),
    alphaAccess: (
      accountId: string,
      b: {
        action: "grant" | "revoke" | "set" | "days";
        days?: number;
        expires_at?: string;
      },
    ) => put<TrainingStatus>(`/api/alpha/training/${accountId}`, b),
  },
  ui: {
    get: () => get<UiPrefs>("/api/me/ui"),
    set: (
      b: Partial<Omit<UiPrefs, "pinned_rooms" | "recent">> & {
        pinned_rooms?: string[];
      },
    ) => put<UiPrefs>("/api/me/ui", b),
    recent: (kind: "room" | "conversation", id: string) =>
      post<{ ok: boolean }>("/api/me/ui/recent", { kind, id }),
  },
  trash: {
    list: () =>
      get<{ items: TrashItem[]; retention_days: number }>("/api/trash"),
    restore: (items: ItemRef[]) =>
      post<{
        done: string[];
        failed: { id: string; error: string }[];
        notes: string[];
      }>("/api/trash/restore", { items }),
    remove: (items: ItemRef[]) =>
      post<{ done: string[]; failed: { id: string; error: string }[] }>(
        "/api/trash/delete",
        { items },
      ),
    archive: () => get<{ items: ArchiveItem[] }>("/api/archive"),
  },
  bulk: (b: {
    kind: ItemKind;
    ids: string[];
    action: BulkAction;
    status?: string;
    floor_id?: string | null;
  }) =>
    post<{ done: string[]; failed: { id: string; error: string }[] }>(
      "/api/bulk",
      b,
    ),
  skills: {
    list: () => get<SkillInfo[]>("/api/skills"),
    get: (id: string) => get<SkillDetail>(`/api/skills/${id}`),
    create: (b: SkillInput) => post<SkillDetail>("/api/skills", b),
    update: (id: string, b: SkillInput) =>
      put<SkillDetail>(`/api/skills/${id}`, b),
    remove: (id: string) => del(`/api/skills/${id}`),
    library: () =>
      get<{
        source: { author: string; license: string; url: string };
        skills: SkillCandidate[];
      }>("/api/skills/builtin"),
    installBuiltin: (name: string) =>
      post<SkillDetail>(`/api/skills/builtin/${encodeURIComponent(name)}`),
    previewImport: (url: string) =>
      post<{
        repository: string;
        ref: string;
        path: string;
        skills: SkillCandidate[];
      }>("/api/skills/import/preview", {
        url,
      }),
    importGithub: (url: string, names: string[], language_note: boolean) =>
      post<{ skills: (SkillInfo & { created: boolean })[] }>(
        "/api/skills/import",
        { url, names, language_note },
      ),
    upload: (file: File, language_note: boolean) => {
      const form = new FormData();
      form.append("file", file);
      return post<{ skills: (SkillInfo & { created: boolean })[] }>(
        `/api/skills/upload?language_note=${language_note}`,
        form,
      );
    },
  },
  customTools: {
    list: () => get<CustomToolInfo[]>("/api/custom-tools"),
    get: (id: string) => get<CustomToolInfo>(`/api/custom-tools/${id}`),
    create: (b: CustomToolInput) =>
      post<CustomToolInfo>("/api/custom-tools", b),
    update: (id: string, b: CustomToolInput) =>
      put<CustomToolInfo>(`/api/custom-tools/${id}`, b),
    remove: (id: string) => del(`/api/custom-tools/${id}`),
    test: (id: string, args: Record<string, unknown>, roomId?: string | null) =>
      post<{ ok: boolean; result: string }>(`/api/custom-tools/${id}/test`, {
        arguments: args,
        room_id: roomId ?? null,
      }),
  },
  notifications: {
    list: (
      f: {
        unread?: boolean;
        kind?: string;
        before?: string;
        limit?: number;
      } = {},
    ) => {
      const q = new URLSearchParams();
      for (const [k, v] of Object.entries(f))
        if (v !== undefined && v !== "" && v !== false) q.set(k, String(v));
      return get<{ items: InboxItem[]; unread: number }>(
        `/api/notifications?${q}`,
      );
    },
    unread: () => get<{ unread: number }>("/api/notifications/unread"),
    read: (b: { ids?: string[]; all?: boolean; read?: boolean }) =>
      post<{ unread: number }>("/api/notifications/read", b),
    remove: (id: string) => del(`/api/notifications/${id}`),
    prefs: () => get<NotifyPrefsInfo>("/api/me/notifications"),
    setPrefs: (b: {
      prefs?: Record<string, NotifyChannel[]>;
      email?: string;
    }) => put<NotifyPrefsInfo>("/api/me/notifications", b),
    test: () =>
      post<{ channels: NotifyChannel[] }>("/api/me/notifications/test"),
    smtp: () => get<SmtpSettings>("/api/settings/smtp"),
    setSmtp: (b: SmtpInput) => put<SmtpSettings>("/api/settings/smtp", b),
    testSmtp: () =>
      post<{ ok: boolean; to: string }>("/api/settings/smtp/test"),
  },
  settings: {
    get: () => get<Settings>("/api/settings"),
    update: (body: Partial<Omit<Settings, "default_pricing">>) =>
      put<Settings>("/api/settings", body),
  },
  usage: () => get<Usage>("/api/usage"),
  sandbox: () => get<SandboxStatus>("/api/sandbox"),
  search: (
    q: string,
    opts: { types?: string; since?: string; until?: string } = {},
  ) => {
    const qs = new URLSearchParams({ q });
    for (const [k, v] of Object.entries(opts)) if (v) qs.set(k, v);
    return get<SearchResults>(`/api/search?${qs}`);
  },
  records: {
    tables: (roomId: string) =>
      get<RecordTable[]>(`/api/rooms/${roomId}/records`),
    rows: (
      roomId: string,
      table: string,
      opts: { status?: string; q?: string } = {},
    ) => {
      const q = new URLSearchParams({ limit: "500" });
      if (opts.status !== undefined) q.set("status", opts.status);
      if (opts.q) q.set("q", opts.q);
      return get<{ total: number; items: RoomRecord[] }>(
        `/api/rooms/${roomId}/records/${encodeURIComponent(table)}?${q}`,
      );
    },
    update: (
      roomId: string,
      table: string,
      id: number,
      b: { status?: string; data?: Record<string, unknown> },
    ) =>
      put<RoomRecord>(
        `/api/rooms/${roomId}/records/${encodeURIComponent(table)}/${id}`,
        b,
      ),
    remove: (roomId: string, table: string, id: number) =>
      del(`/api/rooms/${roomId}/records/${encodeURIComponent(table)}/${id}`),
    removeTable: (roomId: string, table: string) =>
      del(`/api/rooms/${roomId}/records/${encodeURIComponent(table)}`),
    csvUrl: (roomId: string, table: string) =>
      withBase(
        `/api/rooms/${roomId}/records/${encodeURIComponent(table)}/export.csv`,
      ),
    pdfUrl: (roomId: string, table: string) =>
      withBase(
        `/api/rooms/${roomId}/records/${encodeURIComponent(table)}/export.pdf`,
      ),
  },
  proposals: {
    list: (status: string) =>
      get<ProposalList>(`/api/proposals?status=${encodeURIComponent(status)}`),
    decide: (
      id: string,
      b: {
        approved: boolean;
        note?: string;
        payload?: Record<string, unknown>;
      },
    ) => post<Proposal>(`/api/proposals/${id}/decide`, b),
  },
  company: {
    get: () => get<CompanyProfileInfo>("/api/company-profile"),
    save: (profile: CompanyProfileInfo["profile"]) =>
      put<CompanyProfileInfo>("/api/company-profile", { profile }),
  },
  connectors: {
    list: () => get<Connector[]>("/api/connectors"),
    get: (id: string) => get<Connector>(`/api/connectors/${id}`),
    create: (b: ConnectorInput) => post<Connector>("/api/connectors", b),
    update: (id: string, b: ConnectorInput) =>
      put<Connector>(`/api/connectors/${id}`, b),
    remove: (id: string) => del(`/api/connectors/${id}`),
    operations: (
      id: string,
      operations: Record<string, { enabled?: boolean; approval?: boolean }>,
    ) => put<Connector>(`/api/connectors/${id}/operations`, { operations }),
    test: (
      id: string,
      body: {
        operation?: string;
        arguments?: Record<string, unknown>;
        sql?: string;
      },
    ) =>
      post<{ ok: boolean; result: string }>(`/api/connectors/${id}/test`, body),
  },
  channels: {
    list: (roomId: string) =>
      get<ChatChannel[]>(`/api/rooms/${roomId}/channels`),
    create: (roomId: string, b: ChatChannelInput) =>
      post<ChatChannel>(`/api/rooms/${roomId}/channels`, b),
    update: (id: string, b: ChatChannelInput) =>
      put<ChatChannel>(`/api/channels/${id}`, b),
    remove: (id: string) => del(`/api/channels/${id}`),
    messages: (id: string) =>
      get<ChannelLogRow[]>(`/api/channels/${id}/messages`),
    registerDiscord: (id: string) =>
      post<{ commands: number }>(`/api/channels/${id}/discord/commands`),
    summaryNow: (id: string) => post(`/api/channels/${id}/summary`),
    accounts: () => get<ChatAccount[]>("/api/me/chat-accounts"),
    linkCode: () =>
      post<{ code: string; minutes: number }>("/api/me/chat-link-code"),
    unlink: (id: number) => del(`/api/me/chat-accounts/${id}`),
  },
  pending: () =>
    get<{ items: PendingItem[]; reviews: PendingReview[] }>("/api/pending"),
  approvals: {
    bulk: (items: { run_id: string; id: string }[], approved: boolean) =>
      post<{
        done: string[];
        failed: { run_id: string; id: string; error: string }[];
      }>("/api/approvals/bulk", {
        items,
        approved,
      }),
    rules: () => get<RoomApprovalRules[]>("/api/approval-rules"),
    addRule: (
      roomId: string,
      b: { tool: string; agent_id?: string | null; approve_pending?: boolean },
    ) =>
      post<{ rules: ApprovalRule[]; approved: number }>(
        `/api/rooms/${roomId}/approval-rules`,
        b,
      ),
    removeRule: (roomId: string, ruleId: string) =>
      del(`/api/rooms/${roomId}/approval-rules/${ruleId}`),
  },
  tasks: {
    list: (f: TaskFilters) => {
      const q = new URLSearchParams();
      for (const [k, v] of Object.entries(f))
        if (v !== undefined && v !== "") q.set(k, String(v));
      return get<BoardTask[]>(`/api/tasks?${q}`);
    },
    get: (id: string) => get<TaskDetail>(`/api/tasks/${id}`),
    create: (b: TaskInput) => post<BoardTask>("/api/tasks", b),
    /** The same task in several rooms (a copy each), or in every room you can use. */
    createMany: (b: TaskInput & { room_ids?: string[]; all_rooms?: boolean }) =>
      post<BoardTask[]>("/api/tasks/batch", b),
    fromTemplate: (b: {
      room_id: string;
      template_id: string;
      values: Record<string, string | boolean>;
      due_date?: string | null;
      priority?: string | null;
    }) => post<BoardTask>("/api/tasks/from-template", b),
    postpone: (id: string, due_date: string, reason = "") =>
      post<BoardTask>(`/api/tasks/${id}/postpone`, { due_date, reason }),
    update: (id: string, b: TaskInput) => put<BoardTask>(`/api/tasks/${id}`, b),
    move: (id: string, status: TaskStatus, order: string[]) =>
      post<BoardTask>(`/api/tasks/${id}/move`, { status, order }),
    remove: (id: string) => del(`/api/tasks/${id}`),
    start: (id: string) => post<{ run_id: string }>(`/api/tasks/${id}/start`),
    review: (id: string, approve: boolean, feedback = "") =>
      post<BoardTask & { run_id: string | null }>(`/api/tasks/${id}/review`, {
        approve,
        feedback,
      }),
    comment: (id: string, text: string) =>
      post<TaskComment>(`/api/tasks/${id}/comments`, { text }),
    check: (id: string, itemId: string, done: boolean) =>
      post<TaskDetail>(`/api/tasks/${id}/checklist/${itemId}`, { done }),
  },
  audit: {
    list: (f: AuditFilters, beforeId?: number | null) =>
      get<{
        items: AuditEntry[];
        next_before_id: number | null;
        all_users: boolean;
      }>(`/api/audit?${auditQuery(f, beforeId)}`),
    csvUrl: (f: AuditFilters) =>
      withBase(`/api/audit/export.csv?${auditQuery(f)}`),
  },
  backups: {
    list: () =>
      get<{ items: BackupInfo[]; auto: BackupAuto; dir: string }>(
        "/api/backups",
      ),
    create: (b: { include_workspaces: boolean; password?: string | null }) =>
      post<BackupInfo>("/api/backups", b),
    remove: (name: string) => del(`/api/backups/${encodeURIComponent(name)}`),
    url: (name: string) => withBase(`/api/backups/${encodeURIComponent(name)}`),
    upload: (file: File) => {
      const form = new FormData();
      form.append("file", file);
      return post<BackupInfo>("/api/backups/upload", form);
    },
    restore: (
      name: string,
      b: { password?: string | null; allow_key_mismatch?: boolean },
    ) =>
      post<BackupInfo & { safety_backup: string; key_replaced: boolean }>(
        `/api/backups/${encodeURIComponent(name)}/restore`,
        b,
      ),
    setAuto: (b: BackupAuto) => put<BackupAuto>("/api/backups/auto", b),
  },
  credentials: {
    list: () => get<Credential[]>("/api/credentials"),
    create: (b: {
      room_id?: string | null;
      label: string;
      provider: string;
      secret: string;
      base_url?: string | null;
      is_default?: boolean;
    }) => post<Credential>("/api/credentials", b),
    update: (
      id: string,
      b: Partial<{
        label: string;
        secret: string;
        base_url: string;
        is_default: boolean;
      }>,
    ) => patch<Credential>(`/api/credentials/${id}`, b),
    remove: (id: string) => del(`/api/credentials/${id}`),
    test: (id: string) =>
      post<{ ok: boolean; message: string }>(`/api/credentials/${id}/test`),
    testUnsaved: (b: {
      provider: string;
      secret: string;
      base_url?: string | null;
    }) => post<{ ok: boolean; message: string }>("/api/credentials/test", b),
  },
  agents: {
    list: () => get<Agent[]>("/api/agents"),
    get: (id: string) => get<Agent>(`/api/agents/${id}`),
    update: (id: string, b: AgentInput) => put<Agent>(`/api/agents/${id}`, b),
    duplicate: (id: string) => post<Agent>(`/api/agents/${id}/duplicate`),
    versions: (id: string) =>
      get<AgentVersionRow[]>(`/api/agents/${id}/versions`),
    /** The system prompt as the next run gets it (library prompts, {{variables}} filled in). */
    promptPreview: (id: string) =>
      get<{ text: string; unknown: string[] }>(
        `/api/agents/${id}/prompt-preview`,
      ),
    version: (id: string, v: number) =>
      get<AgentVersionDetail>(`/api/agents/${id}/versions/${v}`),
    restore: (id: string, v: number) =>
      post<Agent>(`/api/agents/${id}/versions/${v}/restore`),
    copy: (id: string, roomId: string) =>
      post<Agent>(`/api/agents/${id}/copy`, { room_id: roomId }),
    remove: (id: string) => del(`/api/agents/${id}`),
  },
  floors: {
    list: () => get<Floor[]>("/api/floors"),
    create: (name: string) => post<Floor>("/api/floors", { name }),
    update: (id: string, name: string, budget?: number | null) =>
      put<Floor>(
        `/api/floors/${id}`,
        budget === undefined ? { name } : { name, budget_usd: budget },
      ),
    remove: (id: string) => del(`/api/floors/${id}`),
    order: (ids: string[]) =>
      put<Floor[]>("/api/floors/order", { floor_ids: ids }),
  },
  rooms: {
    list: () => get<Room[]>("/api/rooms"),
    setFloor: (id: string, floorId: string | null) =>
      put<{ id: string; floor_id: string | null }>(`/api/rooms/${id}/floor`, {
        floor_id: floorId,
      }),
    get: (id: string) => get<Room>(`/api/rooms/${id}`),
    variables: (id: string) =>
      get<RoomVariableValue[]>(`/api/rooms/${id}/variables`),
    create: (b: RoomInput) => post<Room>("/api/rooms", b),
    agents: (id: string) => get<Agent[]>(`/api/rooms/${id}/agents`),
    createAgent: (id: string, b: AgentInput) =>
      post<Agent>(`/api/rooms/${id}/agents`, b),
    reorder: (id: string, agentIds: string[]) =>
      put<Agent[]>(`/api/rooms/${id}/agents/order`, { agent_ids: agentIds }),
    update: (id: string, b: RoomInput) => put<Room>(`/api/rooms/${id}`, b),
    exportUrl: (id: string) => withBase(`/api/rooms/${id}/export`),
    import: (data: unknown, name?: string) =>
      post<CreatedRoom>("/api/rooms/import", { data, name }),
    generateCritic: (
      id: string,
      b: { brief: string; min_rounds: number; max_rounds: number },
    ) =>
      post<{ agent_id: string; room: Room }>(
        `/api/rooms/${id}/critic/generate`,
        b,
      ),
    remove: (id: string) => del(`/api/rooms/${id}`),
    conversations: (id: string) =>
      get<Conversation[]>(`/api/rooms/${id}/conversations`),
    createConversation: (id: string, title = "") =>
      post<Conversation>(`/api/rooms/${id}/conversations`, { title }),
    files: (id: string) =>
      get<{ path: string; size: number; modified: number }[]>(
        `/api/rooms/${id}/files`,
      ),
    preview: (id: string, path: string) =>
      get<FilePreview>(
        `/api/rooms/${id}/preview/${path.split("/").map(encodeURIComponent).join("/")}`,
      ),
    fileUrl: (id: string, path: string, inline = false) =>
      withBase(
        `/api/rooms/${id}/files/${path.split("/").map(encodeURIComponent).join("/")}${inline ? "?inline=1" : ""}`,
      ),
    upload: (id: string, files: File[]) => {
      const form = new FormData();
      for (const f of files) form.append("files", f);
      return post<AttachmentRef[]>(`/api/rooms/${id}/uploads`, form);
    },
  },
  kb: {
    list: () => get<KnowledgeBase[]>("/api/kb"),
    get: (id: string) => get<KnowledgeBase>(`/api/kb/${id}`),
    create: (b: KnowledgeBaseInput) => post<KnowledgeBase>("/api/kb", b),
    update: (id: string, b: KnowledgeBaseInput) =>
      put<KnowledgeBase>(`/api/kb/${id}`, b),
    remove: (id: string) => del(`/api/kb/${id}`),
    reindex: (id: string) => post(`/api/kb/${id}/reindex`),
    search: (id: string, query: string, top_k = 8) =>
      post<SearchHit[]>(`/api/kb/${id}/search`, { query, top_k }),
    documents: (id: string) => get<KBDocument[]>(`/api/kb/${id}/documents`),
    document: (id: string, docId: string) =>
      get<{
        document: KBDocument;
        text: string;
        chunks: {
          id: number;
          text: string;
          context: string;
          meta: SearchHit["meta"];
        }[];
      }>(`/api/kb/${id}/documents/${docId}`),
    upload: (id: string, files: File[]) => {
      const form = new FormData();
      for (const f of files) form.append("files", f);
      return post<UploadResult[]>(`/api/kb/${id}/documents`, form);
    },
    retry: (id: string, docId: string) =>
      post(`/api/kb/${id}/documents/${docId}/retry`),
    removeDocument: (id: string, docId: string) =>
      del(`/api/kb/${id}/documents/${docId}`),
    memories: (id: string) => get<Memory[]>(`/api/kb/${id}/memories`),
    addMemory: (id: string, content: string, tags: string[]) =>
      post<Memory>(`/api/kb/${id}/memories`, { content, tags }),
    editMemory: (id: string, mid: number, content: string, tags: string[]) =>
      put<Memory>(`/api/kb/${id}/memories/${mid}`, { content, tags }),
    removeMemory: (id: string, mid: number) =>
      del(`/api/kb/${id}/memories/${mid}`),
    syncInfo: () =>
      get<{ roots: string[]; oauth_callback: string }>("/api/kb/sync-info"),
    sources: (id: string) => get<KBSource[]>(`/api/kb/${id}/sources`),
    createSource: (id: string, b: KBSourceInput) =>
      post<KBSource>(`/api/kb/${id}/sources`, b),
    updateSource: (id: string, sid: string, b: KBSourceInput) =>
      put<KBSource>(`/api/kb/${id}/sources/${sid}`, b),
    removeSource: (id: string, sid: string, keepDocuments: boolean) =>
      del(`/api/kb/${id}/sources/${sid}?keep_documents=${keepDocuments}`),
    syncSource: (id: string, sid: string) =>
      post(`/api/kb/${id}/sources/${sid}/sync`),
    oauthStart: (id: string, sid: string) =>
      get<{ url: string; redirect_uri: string }>(
        `/api/kb/${id}/sources/${sid}/oauth/start?origin=${encodeURIComponent(window.location.origin)}`,
      ),
  },
  mcp: {
    list: () => get<McpServer[]>("/api/mcp"),
    presets: () => get<McpPreset[]>("/api/mcp/presets"),
    get: (id: string) => get<McpServer>(`/api/mcp/${id}`),
    create: (b: McpServerInput) => post<McpServer>("/api/mcp", b),
    update: (id: string, b: McpServerInput) =>
      put<McpServer>(`/api/mcp/${id}`, b),
    remove: (id: string) => del(`/api/mcp/${id}`),
    refresh: (id: string) => post<McpServer>(`/api/mcp/${id}/refresh`),
    call: (id: string, tool: string, args: Record<string, unknown>) =>
      post<{ ok: boolean; content: string }>(`/api/mcp/${id}/call`, {
        tool,
        arguments: args,
      }),
    logs: (id: string) => get<{ log: string }>(`/api/mcp/${id}/logs`),
  },
  conversations: {
    get: (id: string) =>
      get<{ conversation: Conversation; messages: ChatMessage[]; runs: Run[] }>(
        `/api/conversations/${id}`,
      ),
    rename: (id: string, title: string) =>
      patch<Conversation>(`/api/conversations/${id}`, { title }),
    remove: (id: string) => del(`/api/conversations/${id}`),
    send: (id: string, text: string, attachments: AttachmentRef[] = []) =>
      post<{ run_id: string }>(`/api/conversations/${id}/messages`, {
        text,
        attachments,
      }),
  },
  schedules: {
    list: (roomId: string) => get<Schedule[]>(`/api/rooms/${roomId}/schedules`),
    create: (roomId: string, b: ScheduleInput) =>
      post<Schedule>(`/api/rooms/${roomId}/schedules`, b),
    update: (id: string, b: ScheduleInput) =>
      put<Schedule>(`/api/schedules/${id}`, b),
    remove: (id: string) => del(`/api/schedules/${id}`),
    run: (id: string) =>
      post<{ run_id: string; schedule: Schedule }>(`/api/schedules/${id}/run`),
    enableWebhook: (id: string) =>
      post<{ token: string; path: string; schedule: Schedule }>(
        `/api/schedules/${id}/webhook`,
      ),
    disableWebhook: (id: string) => del(`/api/schedules/${id}/webhook`),
  },
  runs: {
    get: (id: string) =>
      get<{
        run: Run;
        active: boolean;
        approvals_enabled: boolean | null;
        events: RunEvent[];
      }>(`/api/runs/${id}`),
    usage: (id: string) => get<UsageBreakdown>(`/api/runs/${id}/usage`),
    rate: (id: string, rating: number | null, comment = "") =>
      put<Run>(`/api/runs/${id}/rating`, { rating, comment }),
    rerun: (id: string) =>
      post<{ run_id: string; conversation_id: string }>(
        `/api/runs/${id}/rerun`,
      ),
    streamUrl: (id: string, after = 0) =>
      withBase(`/api/runs/${id}/stream?after=${after}`),
    cancel: (id: string) => post(`/api/runs/${id}/cancel`),
    decide: (id: string, approvalId: string, approved: boolean) =>
      post(`/api/runs/${id}/approvals/${approvalId}`, { approved }),
    answer: (id: string, questionId: string, answer: string) =>
      post(`/api/runs/${id}/questions/${questionId}`, { answer }),
    setApprovals: (id: string, enabled: boolean) =>
      post(`/api/runs/${id}/approvals_enabled`, { enabled }),
  },
};

function auditQuery(f: AuditFilters, beforeId?: number | null) {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(f)) if (v) q.set(k, v);
  if (beforeId) q.set("before_id", String(beforeId));
  return q.toString();
}

/** A {{variable}} of a room (room.config.variables). */
export interface RoomVariable {
  name: string;
  value: string;
  description?: string;
}

/** What a room's runs see: built-ins, inherited from parent rooms, the room's own. */
export interface RoomVariableValue {
  name: string;
  value: string;
  builtin: boolean;
  room_id?: string;
  room_name?: string;
}

export type TemplateFieldType =
  "text" | "textarea" | "number" | "date" | "select" | "checkbox";

export interface TaskTemplateField {
  key: string;
  label: string;
  type: TemplateFieldType;
  required?: boolean;
  options?: string[];
  default?: string;
  help?: string;
}

/** A task template of a room (room.config.task_templates): a form that fills in the task. */
export interface TaskTemplate {
  id?: string;
  name: string;
  description?: string;
  title: string;
  body?: string;
  priority?: TaskPriority;
  labels?: string[];
  needs_review?: boolean;
  due_in_days?: number | null;
  fields: TaskTemplateField[];
}

export type NotifyChannel = "inapp" | "chat" | "email";

export interface InboxItem {
  id: string;
  kind: string;
  title: string;
  body: string;
  /** A path in the app (without the building prefix). */
  link: string;
  room_id: string | null;
  data: Record<string, unknown>;
  read: boolean;
  created_at: string;
}

export interface NotifyPrefsInfo {
  kinds: {
    id: string;
    label: I18nText;
    description: I18nText;
    default: NotifyChannel[];
  }[];
  prefs: Record<string, NotifyChannel[]>;
  email: string;
  email_available: boolean;
  chat_accounts: string[];
}

export interface SmtpInput {
  enabled: boolean;
  host: string;
  port: number;
  security: "starttls" | "ssl" | "none";
  username: string;
  /** Left out = keep the saved one, "" = remove it. */
  password?: string | null;
  from_addr: string;
  from_name: string;
}

export interface SmtpSettings extends Omit<SmtpInput, "password"> {
  has_password: boolean;
  allow_private: boolean;
}

export interface RoomStats {
  room_id: string;
  name: string;
  floor_id: string | null;
  runs: number;
  completed: number;
  failed: number;
  success_rate: number | null;
  avg_duration_s: number | null;
  cost_usd: number;
  avg_cost_usd: number | null;
  rating_avg: number | null;
  ratings: number;
  tool_calls: number;
  tool_errors: number;
  tool_error_rate: number | null;
  tasks_done: number;
  avg_task_hours: number | null;
  avg_task_cost_usd: number | null;
}

export interface AgentStats {
  agent_id: string | null;
  name: string;
  room_id: string | null;
  room_name: string;
  runs: number;
  success_rate: number | null;
  cost_usd: number;
  tool_calls: number;
  tool_errors: number;
  tool_error_rate: number | null;
}

export interface EvalTrend {
  set_id: string;
  name: string;
  room_id: string;
  points: {
    eval_run_id: string;
    at: string;
    pass_rate: number | null;
    avg_score: number | null;
    cases: number;
  }[];
  regression: string[];
}

export interface StatsData {
  days: number;
  since: string;
  totals: {
    runs: number;
    success_rate: number | null;
    cost_usd: number;
    tool_calls: number;
    tool_errors: number;
    tasks_done: number;
  };
  rooms: RoomStats[];
  agents: AgentStats[];
  daily: { date: string; runs: number; failed: number; cost_usd: number }[];
  tools: {
    tool: string;
    calls: number;
    errors: number;
    error_rate: number | null;
  }[];
  evals: EvalTrend[];
  floors: {
    floor_id: string;
    name: string;
    rooms: number;
    budget_usd: number | null;
    spent_month_usd: number;
    share: number | null;
  }[];
}

export type CustomParamType =
  "string" | "number" | "integer" | "boolean" | "array";

export interface CustomToolParam {
  name: string;
  type: CustomParamType;
  description?: string;
  required?: boolean;
  enum?: string[];
}

export interface NameValue {
  name: string;
  value: string;
}

export interface CustomToolConfig {
  // http
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  url?: string;
  query?: NameValue[];
  headers?: NameValue[];
  body_type?: "none" | "json" | "form" | "text";
  body?: string;
  form?: NameValue[];
  result_path?: string;
  max_chars?: number;
  // python
  code?: string;
  timeout?: number;
}

export interface CustomToolInput {
  name: string;
  label: string;
  description: string;
  kind: "http" | "python";
  params: CustomToolParam[];
  config: CustomToolConfig;
  /** By name: a value sets it, "" removes it; left out keeps all. */
  secrets?: Record<string, string>;
  requires_approval: boolean;
  allow_private: boolean;
  enabled: boolean;
}

export interface CustomToolInfo extends Omit<CustomToolInput, "secrets"> {
  id: string;
  schema: ToolInfo["parameters"];
  secret_names: string[];
  version: number;
  created_by: string | null;
  updated_at: string;
  can_edit: boolean;
  used_by?: {
    agent_id: string;
    agent_name: string;
    room_id: string;
    room_name: string;
  }[];
}

export type ItemKind = "rooms" | "conversations" | "tasks";
export type ItemRef = { kind: ItemKind; id: string };
export type BulkAction = "archive" | "unarchive" | "trash" | "move" | "floor";

export interface TrashItem extends ItemRef {
  name: string;
  room_id: string | null;
  room_name: string;
  deleted_at: string;
  deleted_by: string | null;
  deleted_by_name: string;
  expires_at: string;
}

export interface ArchiveItem extends ItemRef {
  name: string;
  room_id: string;
  room_name: string;
  archived_at: string;
  can_manage: boolean;
}

export type SortMode = "custom" | "az" | "za" | "newest" | "oldest" | "updated";

export interface UiPrefs {
  pinned_rooms: { id: string; name: string; archived: boolean }[];
  recent: {
    kind: "room" | "conversation";
    id: string;
    at: string;
    name: string;
    room_id: string;
    room_name: string;
  }[];
  /** Menu paths in your order and the hidden ones (also "pinned" and "recent" blocks). */
  nav_order: string[];
  nav_hidden: string[];
  sort: Record<string, SortMode>;
  room_order: string[];
  /** Menu: groups with their items listed ("open") or groups opened by a click ("collapsed"). */
  nav_style: "open" | "collapsed";
  nav_open: string[];
  /** "simple" hides advanced parts of the UI. */
  mode: "simple" | "advanced";
  /** New rooms through a step-by-step wizard. */
  room_wizard: boolean;
  nav_position: "left" | "right" | "top" | "bottom";
  /** The side menu folded to icons. */
  nav_rail: boolean;
  motion: "full" | "reduced" | "off";
  page_align: "center" | "left";
  /** The look of the app (the same in every building). */
  theme: string;
  /** The simple chat: show every step of a run (developer view). */
  chat_developer: boolean;
}

export interface TrainingStatus {
  status: "granted" | "revoked" | "expired" | "none";
  days: number;
  first_login_at: string | null;
  expires_at: string | null;
  building: { id: string; slug: string; prefix: string } | null;
}

export interface AlphaTrainee {
  account_id: string;
  username: string;
  display_name: string;
}

export type TrainingStep =
  | "message"
  | "approval"
  | "task"
  | "template"
  | "knowledge"
  | "pin"
  | "view_as";

export interface TrainingHere {
  training: boolean;
  owner?: boolean;
  expires_at?: string | null;
  role_id?: string;
  roles?: { id: string; name: string }[];
  steps?: { id: TrainingStep; done: boolean }[];
}
