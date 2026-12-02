# Agent Studio – notes for AI assistants

Local, single-user multi-agent platform. Backend: FastAPI + SQLAlchemy (SQLite) + Alembic, Python 3.12+.
Frontend: React 19 + TypeScript + Vite. The owner speaks Czech; UI is bilingual (cs/en).

## Commands

```bash
# backend (from backend/)
../.venv/bin/pip install -r requirements-dev.txt
../.venv/bin/pytest -q
../.venv/bin/ruff check app migrations tests ../tester ../sandbox && ../.venv/bin/ruff format app migrations tests ../tester ../sandbox
../.venv/bin/alembic revision --autogenerate -m "..."   # after changing app/models.py

# frontend (from frontend/)
npm ci && npm run build        # tsc -b + vite build
npm run dev                    # proxies /api to :8000

./scripts/dev.sh               # both, with reload
docker compose up -d --build   # production-like, http://localhost:8000
```

## Layout

- Buildings (`buildings.py`, `alpha_db.py`, `accounts.py`, `bootstrap.py`, `api/alpha.py`): every request/task runs
  inside one building (ContextVar set by `BuildingMiddleware` from `/b/<slug>/…`, else the main building).
  `db.SessionLocal()`, `get_settings().data_dir` / `database_url` / `workspaces_dir` / `sync_dir` and the
  encryption key all follow `buildings.current()` – background loops (scheduler, sync, ingest queue) must wrap
  work in `buildings.use(b)`. The alpha DB (`data/alpha.db`, own Alembic dir `migrations_alpha/`) holds
  buildings, accounts (login, password, `is_alpha`) and the alpha log; a building's `users` row has the same id
  as the account (role, limits, `via_alpha`). Server-level things (stdio MCP, private network, code outside the
  sandbox, sandbox internet, extra sync roots) check `Principal.server_level()` / `Building.trusted`.

- `backend/app/providers/` – model adapters behind `Provider.chat()`. Assistant turns keep the provider's
  raw payload (`ChatMessage.raw`) and it is echoed back unchanged (Claude thinking blocks, Gemini thought
  signatures) – do not strip or rebuild it.
- `backend/app/tools/` – agent tools (`Tool.run()`); file tools must go through `safe_path()`.
  `tools/browser.py`: Playwright Chromium, a context per (run, agent) closed in `RunManager._finish`; every request
  is routed through a private-address guard (`browser_manager.allow_private` only in tests).
- Code sandbox: `sandbox/server.py` (own container in docker-compose, `network_mode: none`, only `data/workspaces`
  mounted, unix socket in a shared volume; per-run rlimits + process-group kill; as root it gives every workspace
  its own uid (`.sandbox-uids.json`), chowns it 0700, makes the folders above 0711 and a private TMPDIR per run, so
  rooms/buildings cannot see each other – keep that when changing it; after the last run of a room its files go back
  to the app user `SANDBOX_APP_UID` (1000 = studio), else the app could no longer read them). The app talks to it via
  `app/sandbox.py` (`AGENT_STUDIO_SANDBOX_SOCKET`); `run_python` uses it when configured, `run_code` requires it.
  Never give the app container Docker access.
- `backend/app/engine/` – `agent_loop.run_agent()` (model ↔ tools loop, approvals, budget),
  `context.RunContext` (events, approvals, budget), `runner.RunManager` (DB, credentials, background runs),
  `strategies/` (single, manager, pipeline, discussion, workflow – a graph from `room.config.workflow`, drawn in
  `pages/WorkflowEditor.tsx` with React Flow), `review.py` (quality loop: a critic agent of the
  room reviews the answer and the strategy reruns with feedback; config in `room.config.review`).
- `backend/app/embeddings/` – embedding adapters (`Embedder.embed()`), registered like providers.
- `backend/app/knowledge/` – knowledge bases: extraction, chunking, vectors (sqlite-vec / numpy fallback),
  hybrid search (FTS5 + vectors, RRF), background indexing (`ingest.py`), memories. Agents reach them only
  through tools: `kb_*` (documents/vector kinds) and `memory_*` (memory kind) – keep these two separate.
  Synced sources (`knowledge/sync.py`, `KBSource`, API `api/kb_sources.py`): folder (only inside `data/sync` or
  `AGENT_STUDIO_SYNC_ROOTS`), web/sitemap, RSS/Atom, Google Drive (OAuth, encrypted secret); items become
  `KBDocument`s with `source_id/source_key`. Private-network URLs only for `settings` editors; tests use `sync.TRANSPORT`.
- `backend/app/mcp/` – MCP servers: `client.McpManager` keeps one long-lived connection per server (stdio
  subprocess or streamable HTTP, `mcp` SDK 2.x `Client`), `tools.agent_mcp_tools()` turns a server's cached
  tool list into `McpTool`s named `mcp_<server>_<tool>`. Server env/headers are encrypted; never pass the
  app's own environment to MCP subprocesses.
- `backend/app/connectors/` – `Connector` (kind openapi|database, encrypted `secret`): `openapi.py` (spec → operations,
  `call()`), `database.py` (read-only engines: sqlite `mode=ro`, PG `default_transaction_read_only`, MySQL `SET SESSION
  TRANSACTION READ ONLY`, plus `check_sql()`), `tools.py` (`agent_connector_tools()` from `Agent.connectors`). Area
  `connectors`; private hosts only for `settings` editors (`Connector.allow_private`). `TEST_POSTGRES` runs the PG test.
  Kind `email` (`email.py`): SMTP send tool `mail_<name>_send` (attachments from the workspace via `safe_path`, optional
  `allowed_domains`, signature; approval on by default, `config.approval`); password in `secret`; tests use `email.OUTBOX`.
- `backend/app/team.py` – agents belong to rooms (`Agent.room_id`); every room gets a manager on creation
  (`Room.lead_agent_id`, cannot be deleted); `copy_agent()` copies agents between rooms.
  API keys too: `Credential.room_id` (deleted with the room) or NULL for global keys (knowledge bases,
  fallback); resolution order lives in `keys.resolve_key()`.
- Room hierarchy: `Room.parent_room_id` (a tree, validated in `api/rooms._apply`). Rooms talk only top-down via
  the `delegate_to_room` tool (`tools/rooms.py`, bound per room through `Tool.bind()`), which runs the child
  room through `RunManager.run_child()`.
- Costs: every model call goes through `RunContext.record_usage()` (budget + `run_usage` row per agent/model/role,
  80 % limit warnings). `engine/routing.py`: optional per-agent cheaper model (tool-result steps; its final
  answers are dropped) and stronger fallback model; `adapt_history()` replays other models' turns as plain text –
  needed because raw payloads/tool ids are model-specific.
- `backend/app/scheduler.py` – schedules (`Schedule`: daily/weekly/interval/manual, conversation mode new/ongoing,
  auto-approve) fired by a 30 s loop; public webhook `POST /api/hooks/{id}/{token}` (token stored as SHA-256 only).
  Runs carry `Run.trigger` ({kind: schedule|manual|webhook|subroom, name}).
- `backend/app/room_io.py` – room export/import JSON (`agent-studio.room` v1, no secrets/ids; KBs and MCP servers
  by name), saved templates in `data/templates/*.json`, built-in team templates (cs/en).
- `backend/app/documents.py` – Markdown → DOCX/PDF/HTML, rows → XLSX/CSV (used by `tools/documents.py`) and
  `preview()` for the file preview endpoint. Runs record the workspace files they changed (`Run.files`).
- `backend/app/plugins.py` – registries; extensions in `plugins/*.py` are loaded at startup.
- `frontend/src/lib/timeline.ts` – reduces the SSE event stream into the activity tree.
- Users & permissions: `access.py` (rules = area × all|selected ids × view|use|edit; `Principal`), `api/auth.py`
  (`current()` resolves the session cookie or `Authorization: Bearer as_…` API token to a Principal), `api/guards.py`
  (room/conversation/run access). Every endpoint takes `p: Principal = Depends(current)` and checks it; new
  endpoints must too. Conversations, runs and schedules have `user_id`; a run acts as its user (limits, usage).
- Simple end-user chat (`pages/Chat.tsx`, routes `/chat[/:roomId[/:convId]]`, own layout outside `Shell`): `Role.chat_only`
  (built-in role `user` = "Uživatel", migration 0036, rules editable, cannot be deleted) → `Principal.chat_only`:
  rules clamped to rooms ≤ use (`access.chat_rules`) and `current()` answers 403 `chat_only` to every route not in
  `access.CHAT_ROUTES` – new endpoints the chat needs must be added there. Such users are redirected to `/chat`.
  The "Developer" switch is `ui_prefs.chat_developer`; run steps reuse `Activity`/`QuestionView` exported from
  `RoomView.tsx` (`ConversationHref` context makes sub-run links point into the chat).
- Outgoing: `webhooks.py` (room `Webhook`s and per-request `Run.callback`, HMAC-signed, retried; fired from
  `RunManager._finish` and `RunContext.emit`), `engine/output.py` (room.config.output.schema → `Run.output`).
- `versions.py` – agent versions via a `before_flush` hook (`AgentVersion` snapshots of `VERSION_FIELDS`, author from
  `session.info["user_id"]`); `Run.agent_versions` records what a run used. Rooms (`ROOM_FIELDS`, config without
  `approval_rules`) and custom tools (`TOOL_FIELDS`, no secrets) the same way into `ObjectVersion` (kind, object_id);
  saved templates keep `version` + `history` in their JSON file (`room_io.update_template`). API `api/versions.py`
  (list, detail with previous, restore = a new version); frontend `VersionHistory` in `components/AgentVersions.tsx`.
- `evals.py` – test sets of a room (`EvalSet`/`EvalCase`), runs (`EvalRun`/`EvalResult`): each case is a normal run
  (`trigger.kind = "eval"`), then deterministic checks and an LLM judge (JSON verdict, `parse_verdict`).
- `backup.py` – backups (ZIP: SQLite online-backup snapshot, kb/, templates/, optional workspaces/, optional
  `secret.key.enc` encrypted with a scrypt-derived key) and restore (safety backup first, `reset_engine()`, swap
  files, `run_migrations()`); API `api/backup.py` is admin-only; daily auto backup from the scheduler loop.
- `audit.py` – activity log: `AuditMiddleware` (pure ASGI) records every changing `/api` request after it ran (route
  template, status, principal, source ui/api/…, room resolved from path params, id/name of created objects); never
  store request bodies. Non-request events use `audit.record()` (schedules, webhooks, agents' approval-default tools).
  View: `api/audit.py`, own entries for everyone, all with area `audit: view`.
- `records.py` + `api/records.py` – room records (`RoomRecord`): small tables agents keep across runs via tools
  `records_save` / `records_find` (`tools/records.py`); rows numbered per table (#N), unique by `norm_key()` (fold,
  punctuation, legal forms like s.r.o. ignored) → dedup; UI drawer `components/Records.tsx` (`?panel=records`).
  Read = room use, change = room edit. `tools/chat.py` `chat_post`: posts to the room's channels' `post_to` (skips
  the channel a run came from). Built-in template `templates_job_search.py` (job search workflow; templates may
  carry `room.schedules`, created switched off; workflow steps travel by agent index on export/import).
- `tasks.py` – task board (`Task`, `TaskComment`): backlog → in_progress (a run with `trigger.kind = "task"` in the
  task's conversation, acting as the starting user) → review → done; `run_finished` is a `RunManager.finish_listeners`
  hook, `pick_up()` (scheduler loop) auto-starts backlog tasks of rooms with `config.tasks.auto_start`. Visibility =
  room view; create/run = room use; change = author or room edit. Agent tools `task_create`, `task_list`.
- `api/search.py` – global search (conversations, tasks, rooms/agents, workspace files, KB chunks via FTS, MCP servers,
  connectors, key names, users, roles, activity), filtered like the rest of the API, optional `since`/`until` window;
  the SQLite function `fold()` (registered in `db.py`) makes matching diacritics-insensitive.
- Agent tool entries (`Agent.tools`) may carry `description` / `param_descriptions`: this agent's wording for the
  model, applied by `runner.with_wording()` on a copy (registered tools are shared – never mutate them).
- Tasks: `checklist`, `depends_on` (any room, no cycles, blocks start/pick_up, results passed in the prompt),
  `recurrence` (the `before_flush` hook in `tasks.py` spawns the next occurrence when a task becomes done, once via
  `recurrence.next_id`; `series_id`). PUT leaves these unchanged unless sent. `POST /api/tasks/batch` (room_ids | all_rooms → a copy per room), `POST /api/tasks/{id}/postpone`;
  `Task.due_history` keeps every earlier due date, only admins remove entries (via PUT `due_history`).
- Area `user_tokens`: create/revoke API tokens for other users (`POST /api/users/{id}/tokens`), only when the
  creator `covers()` the target's role; `ApiToken.created_by`.
- Floors (`Floor`, `Room.floor_id`, `api/floors.py`): named groups of rooms on the Rooms page, no permissions of their
  own (manage = rooms edit on all; move a room = edit on it, `PUT /api/rooms/{id}/floor`). The Czech UI calls rooms
  "pokoje" and floors "patra".
- `variables.py` – room variables `{{name}}` (`room.config.variables`, inherited from parent rooms, built-ins room/date/
  weekday/building) rendered into system prompts (`build_runtime`) and task prompts at run time; task templates
  (`room.config.task_templates`, form fields) → `POST /api/tasks/from-template` (`Task.source_ref.template`).
- Prompt library (`prompts.py`, `api/prompts.py`): `PromptCategory` (kinds of agents) / `PromptSnippet` (versioned);
  an agent gets only snippets of its `prompt_categories` or universal ones; `compose()` appends them.
- Skills (`skills.py`, `api/skills.py`, `Skill`, `pages/Skills.tsx`, area `skills`): SKILL.md format (front matter name +
  description, Markdown body, supporting text files in `Skill.files`, other front matter in `meta`, e.g.
  `disable-model-invocation` = only on request). `Agent.skills` + `room.config.skills` (ids; rooms/agents export them by
  name, import re-adds built-in ones). `build_runtime` appends `prompt_section()` (names + descriptions only) and a
  per-agent `SkillTool` (`use_skill` name [+ file]) – progressive disclosure, nothing in a skill is executed. Sources:
  `skills_builtin/` (Matt Pocock's skills, MIT, original text + "In Agent Studio" notes + `LANGUAGE_NOTE`; keep those
  when updating), GitHub archive download (`fetch_github`, hosts github.com/codeload only, tests use `skills.TRANSPORT`),
  upload (.md/.zip), manual. Task tools for them: `task_create` (labels, depends_on), `task_get`, `task_update`.
- `notifications.py` – per-user notification center: `KINDS` (defaults), `User.notify_prefs` {kind: [inapp|chat|email]},
  `notify()` (in-app `Notification` row + bus item `type: inbox`; e-mail via the building's SMTP setting `smtp` /
  encrypted `smtp_password`, chat via `Adapter.send_direct`, both on a background thread; tests: `SYNC`, `OUTBOX`).
  Fed from `RunContext.emit` (`run_event`), task changes (`task_event`) and the scheduler (`due_tick`, `prune`).
  The app-wide bus is shared by all buildings: stream consumers filter by `building_id`.
- `stats.py` + `api/stats.py` – statistics computed on request (runs, `RunUsage`, `tool_result` events via
  `json_extract`, tasks, eval runs); `regression()` also drives `notifications.eval_finished()` (called when an eval
  run ends). `Floor.budget_usd`: monthly budget of a floor's rooms, enforced in `RunManager.start` via
  `floor_month_cost()`.
- `custom_tools.py` + `api/custom_tools.py` – tools without code (`CustomTool`: http template | python in the sandbox,
  `params` → JSON schema, encrypted `secret` for `{{secret.x}}`). Agents get them as `Agent.tools` entries
  `custom:<id>` (`runtime_for()` in `build_runtime`, exported by name). HTTP goes through `GuardedBackend` (checks the
  address actually connected to, no redirects, `trust_env=False`); host fixed by the template; secrets redacted from
  output. Python only via `sandbox.execute`, never locally. Tests use `custom_tools.TRANSPORT`. Area `custom_tools`.
- `trash.py` + `api/trash.py` – archive (`archived_at`: no runs via `trash.unavailable()`, out of default lists) and trash
  (`deleted_at`, purged after 30 days by the scheduler) for rooms, conversations, tasks; DELETE endpoints only trash.
  Trashed rooms are hidden through `Principal.hidden_rooms` (filled by `principal_for`), so `can()` treats them as
  gone – queries that skip `can()` (e.g. `p.ids()` = None) must filter `deleted_at` themselves. `POST /api/bulk`.
- Personal UI (`api/ui_prefs.py`, `User.ui_prefs`): pinned rooms, recent rooms/conversations, menu order/hidden, sort
  per list, own room order; frontend `lib/uiprefs.tsx` (`useUiPrefs`, `sortItems`), `components/NavMenu.tsx`,
  `SortSelect.tsx`, `Shortcuts.tsx` (`?`, `g`+letter). These routes are skipped by the audit log.
  Theme (`auto|light|dark|modern|cool|vip|barbie`) lives on the alpha `Account.theme` (same in every building, set via
  `PUT /api/me/ui`), applied as `<html data-theme>` by `lib/theme.ts` (cached in localStorage); colours are CSS
  variables per `[data-theme]` block at the end of `styles.css` – new colours must use the variables.
  Layout (`App.tsx` `Shell`): `nav_position` left|right|top|bottom (top/bottom = `NavMenu horizontal`, groups as
  `NavPopover`), `nav_rail` (icons only), phone drawer from the button's side; `motion` full|reduced|off →
  `<html data-motion>`. Split view: `useSplit()` (Ctrl+\, event `split:toggle`), `SplitPane` renders `AppRoutes` in its
  own `MemoryRouter` (inside `UNSAFE_LocationContext.Provider value={null}`) – pages must not assume one router or
  read `window.location` for app paths; fixed dialogs stay inside a pane (`.has-split .pane` transform).
- `training.py` + `api/training.py` – practice buildings (`kind = "training"`, one per account, alpha table
  `TrainingAccess`: granted/revoked, days, first_login_at, expires_at): seeded sample data, role `trainee` (no admin
  areas), `VIEW_AS` role switch, building `limits` caps (`names.check_capacity`), no API keys, `NETWORK_TOOLS` left
  out of runs; `cleanup()` (scheduler loop) deletes expired ones. Account-level routes use the session cookie.
- `names.py` – unique names (`ensure_unique` → 409, `unique_name` → "Name (2)" for imports/copies), compared with
  fold() (case, accents, spaces): rooms, floors, agents per room, open tasks per room, KBs, roles, schedules, eval
  sets, webhooks, key labels. New named things should use it too.
- `channels/` – chat channels of a room (`Channel`: slack|discord|teams, encrypted `secret`; only the room's manager
  speaks). Adapters (`slack.py` HMAC v0, `discord.py` Ed25519 interactions, `teams.py` Bot Framework JWT) turn the public
  `POST /api/channels/{id}/events` into `Message`/`Action`; `service.py` links accounts (`LinkCode`, SHA-256, 15 min →
  `ChannelIdentity`), maps threads to conversations (`ChannelThread`), follows runs (approvals/questions as buttons),
  commands (úkol:/souhrn/schválit/vrátit:), daily summaries; `guard.py` = per-channel limits, budget, tool level
  (`manager.start(guard=…)`), injection heuristics. Every message is logged in `ChannelMessage`. Tests use `base.TRANSPORT`.
- Approval center (`api/approvals.py`, `pages/Approvals.tsx`): bulk decisions (`POST /api/approvals/bulk`, rooms use +
  conversation access) and rules `room.config.approval_rules` ({id, tool, agent_id|null}; `approvals.rule_for()` in
  `agent_loop` → event `approval_auto`). Rules change only via their endpoints (room edit): a room PUT keeps them,
  export/import drops them.
- Shared catalog (`catalog.py`, `api/catalog.py`, alpha table `CatalogItem`, `pages/Catalog.tsx`): alpha
  administrators publish a saved template / prompt / custom tool (`payload()`: no secrets, only secret names, never
  `allow_private`; same kind+name = new version); any building lists (area view) and copies (`install()`, area edit:
  template → saved template, prompt → category by name, tool → unique name, off while it needs secrets).
- `tester/` – separate tester app (FastAPI + static UI, port 8100, own SQLite in `tester/data`): scenario groups in
  `tester/scenarios/` run through the public API with a user's API token (`framework.T`: api, can(), room(), run(),
  inbox() for webhooks). New API features should get a scenario; `tester/tests/test_e2e.py` runs all groups.
- Docs: `docs/ARCHITECTURE.md`, `docs/EXTENDING.md` (Czech).

## Conventions

- Working with the owner: when a request is vague or could mean several different things, ask first (briefly, with
  the concrete options) and agree on what is wanted before building – do not spend effort on a guess.
- Every new UI string goes into both dictionaries in `frontend/src/lib/i18n.tsx`.
- Backend registries expose `label`/`description` as `{"cs": ..., "en": ...}`.
- Never let anyone grant more than they have (`Principal.covers()`); API tokens are stored as SHA-256 only.
- Secrets: API keys are Fernet-encrypted (`security.py`); never return or log plaintext keys.
- Tests use the offline `mock` provider; keep them runnable without network or API keys.
- Schema changes always come with an Alembic migration.
- Claude defaults: `claude-opus-5-5`, adaptive thinking, `output_config.effort`, no `temperature`
  (rejected by the API), streaming with `max_tokens` 64000.
- `atlas.py` + `tools/atlas.py` – web atlas for the web automation rooms: `AtlasSite/Page/Element` (what the explorer
  learned, locators verified live), `AtlasTask` (steps, params, schedule in the `Schedule.trigger` format),
  `AtlasScriptVersion` (ES-module Playwright scripts; deploy only after a passing test), `AtlasRun`. Scripts run in the
  stack's shared browser through its runner (`AGENT_STUDIO_BROWSER_RUNNER_URL` / `_TOKEN`, no model involved); the
  explorer drives the same browser through the Playwright MCP server. Snapshots/screenshots/active scripts are files
  in `<data_dir>/web-atlas/` (30 days, current page snapshots kept). `atlas.tick()` runs from `Scheduler.building_tick`
  (in background tasks); a scheduled failure is retried once, two in a row start a repair run (trigger kind `atlas`,
  name `oprava <key>`; `atlas.run_finished` marks it broken if no version was deployed). Sensitive browser actions:
  `McpServer.tool_overrides[tool].approval_if` (regex over the arguments) → always asks a person, refused when
  approvals are off (`agent_loop._sensitive`). Tests: `tests/test_atlas.py` (`atlas.TRANSPORT`).
