# Architektura

```
Browser (React)  ──REST──▶  FastAPI  ──▶  RunManager ──▶ Strategy ──▶ run_agent() ──▶ Provider (Claude/GPT/Gemini/…)
       ▲                       │              │                          │
       └────── SSE events ─────┘          RunContext ◀── emit() ─────────┘──▶ Tool (web, files, python, delegate…)
                                         (events, budget, approvals)
```

## Hlavní pojmy

| Pojem | Kde | Popis |
|---|---|---|
| Agent | `models.Agent` | Patří jednomu roomu (`room_id`, `position`). Role, system prompt, poskytovatel, model, parametry, nástroje, MCP, volitelný klíč |
| Room | `models.Room` | Tým agentů: strategie, manažer (`lead_agent_id`, vzniká s roomem, nejde smazat), limity, schvalování, klíče, znalostní báze. Ostatní agenti roomu jsou členové (`Room.members`) v pořadí `position` |
| Conversation | `models.Conversation` | Vlákno v roomu. Předchozí dotazy a odpovědi jdou agentům jako kontext |
| Run | `models.Run` | Jedno zpracování zprávy: stav, tokeny, cena |
| RunEvent | `models.RunEvent` | Persistovaná časová osa běhu (bez streamovaných fragmentů) |
| Credential | `models.Credential` | Zašifrovaný API klíč (+ base URL). `room_id` = klíč roomu (maže se s ním), `NULL` = globální klíč (znalostní báze, záloha). Hledání klíče je v `app/keys.py` |

Kopírování agenta mezi roomy (`team.copy_agent`) vytvoří nezávislou kopii. Kopie manažera se v cílovém
roomu stane běžným členem. Logika týmu (manažer, výchozí model podle uložených klíčů) je v `app/team.py`.

## Průběh běhu

1. `POST /api/conversations/{id}/messages` → `RunManager.start()`:
   - uloží zprávu a `Run`,
   - vyřeší agenty na `AgentRuntime` (dešifruje klíče a doplní výchozí parametry poskytovatele),
   - spočítá rozpočet (`Budget`) z limitů roomu, globálních limitů a zbytku měsíčního stropu,
   - spustí strategii jako `asyncio` task.
2. Strategie (`engine/strategies/*`) volá `run_agent()`. Ten:
   - volá poskytovatele se streamováním (`text_delta`, `thinking_delta`),
   - po každém volání započítá tokeny a cenu a zkontroluje limit,
   - paralelně spustí požadované nástroje (u rizikových čeká na schválení),
   - opakuje, dokud model neodpoví bez nástrojů nebo nedojde na `max_steps`.
3. Každá událost jde přes `RunContext.emit()`: uloží se do DB (kromě delta fragmentů) a rozešle
   odběratelům SSE.
4. Smyčka kvality (`engine/review.py`, volitelná, `room.config.review`): kritik – běžný agent roomu,
   vyřazený z týmu – posoudí odpověď a vrátí JSON `{pass, score, feedback}` (událost `review`).
   Neprojde-li odpověď (nebo ještě neproběhl `min_rounds`), strategie běží znovu s historií
   „zadání → odpověď → zpětná vazba“, nejvýš `max_rounds` kol.
5. Strategie `workflow` (`engine/strategies/workflow.py`) spouští graf z `room.config.workflow` (`nodes`: start, agent,
   condition, approval, end; `edges` s větví `true`/`false` z podmínek a schválení). Graf se validuje při uložení
   roomu (jeden start, aspoň jeden konec, agenti roomu, bez cyklů). Uzly, jejichž všechny vstupy jsou vyřešené,
   běží paralelně (`asyncio.gather`); neaktivní větve se propagují jako „mrtvé“. Šablony: `{{input}}`, `{{prev}}`,
   `{{node:id}}`, `{{feedback}}`. Schválení používá `ctx.ask_user()` jako nástroj `ask_user`. Editor je
   `frontend/src/pages/WorkflowEditor.tsx` (React Flow).
6. Hierarchie: `Room.parent_room_id` tvoří strom. Nástroj `delegate_to_room` se při startu běhu naváže na
   room (`Tool.bind()`) a nabídne jen jeho přímé podřízené roomy. `RunManager.run_child()` založí v
   podřízeném roomu konverzaci, spustí běh (`Run.parent_run_id`, hloubka max. 4), pošle `subrun_started` /
   `subrun_finished` a počká na odpověď; zastavení rodiče zastaví i potomka.
7. Plány (`scheduler.py`, tabulka `schedules`): smyčka každých 30 s spustí plány s `next_run_at <= teď`
   (`RunManager.start(trigger=…, auto_approve=…)`). Zmeškané běhy se nedohánějí, další termín se počítá od
   teď; když room zrovna běží, zkusí se to za minutu. Webhook `/api/hooks/{id}/{token}` je mimo přihlášení,
   token je uložený jen jako SHA-256.
8. Náklady: každé volání modelu jde přes `RunContext.record_usage()` → rozpočet + řádek `run_usage`
   (agent, model, role main/cheap/strong/tool) a při 80 % limitu jednorázové varování. Směrování modelů
   (`engine/routing.py`, `Agent.routing`): kroky po výsledcích nástrojů může dělat levnější model (jeho
   finální odpověď se zahodí), silnější model převezme agenta po splnění podmínek. Tahy jiného modelu
   se v historii předávají jako text (`adapt_history()`), protože nativní payload (thinking bloky,
   podpisy, tool_use id) patří jen modelu, který ho vytvořil.
9. Konec: uloží se finální odpověď (`Message`) a statistiky (`Run`) a odejde událost `run_finished`.

Každé spuštění agenta má vlastní `span`. Delegovaní agenti mají `parent_span`, takže UI kreslí strom.

## Události (SSE `/api/runs/{id}/stream?after=N`)

`run_started`, `agent_started`, `text_delta`*, `thinking_delta`*, `agent_message`, `llm_call`,
`tool_call`, `approval_required`, `approval_resolved`, `question_asked`, `question_answered`,
`tool_result`, `subrun_started`, `subrun_finished`, `review`, `notice`, `agent_finished`, `run_finished` (obsahuje i `files` – soubory
vytvořené během běhu) (* jen živě, neukládají se).

Klient se může kdykoli znovu připojit s `after=<poslední seq>`. Dokončený běh se přehraje z DB.

Celoaplikační feed `GET /api/events/stream` (`engine/bus.py`) posílá jen zkrácené události
`approval_required`, `question_asked` a `run_finished` všech roomů – z něj frontend
(`lib/notifications.ts`) dělá notifikace prohlížeče.

## Poskytovatelé

Neutrální formát (`providers/base.py`): `ChatMessage` (user / assistant / tool), `ToolCall`, `ToolResult`.
Každý poskytovatel ho převádí na svůj formát (`to_native`). Asistentské tahy si drží `raw` odpověď
poskytovatele a ta se posílá zpět beze změny:

- **Claude**: thinking bloky se podpisy (vyžaduje je API), adaptivní thinking, `effort`,
  automatické cachování promptu a záložní model při odmítnutí (`fallbacks: "default"`).
- **Gemini**: `thought_signature` u volání funkcí (bez nich Gemini odmítne pokračování).
- **OpenAI/kompatibilní**: Chat Completions se streamováním a `stream_options.include_usage`.

## Znalostní báze

```
upload ─▶ data/kb/<kb>/<doc>.<ext> ─▶ IngestManager (fronta na pozadí)
           extract ─▶ chunk_sections ─▶ [kontextové úseky: LLM] ─▶ [embed] ─▶ kb_chunks (+ FTS5 trigger)
```

- `KnowledgeBase.kind`: `documents` (bez vektorů), `vector` (RAG), `memory` (poznámky agentů,
  `KBChunk.document_id = NULL`).
- `kb_chunks`: text, `context` (kontextové úseky), `meta` (strana, nadpis / agent, štítky), `embedding`
  (float32, L2 normalizovaný) a `embedding_model` (`provider:model`).
- Fulltext: virtuální tabulka FTS5 `kb_chunks_fts` (text + kontext, `remove_diacritics`), kterou synchronizují
  triggery z migrace `0002`.
- Vektory: `vec_distance_cosine` ze sqlite-vec nad blobem v `kb_chunks`, filtrováno podle báze a modelu.
  Bez rozšíření se použije numpy po dávkách (`knowledge/vectors.py`).
- Hledání (`knowledge/service.search`): BM25 + vektorové výsledky spojené přes Reciprocal Rank Fusion.
- `index_signature` (embedding + dělení + kontextové úseky) se ukládá u dokumentu. Když se liší od aktuální,
  je dokument „zastaralý“ a čeká na přeindexování.
- Útrata mimo běhy (indexování, testovací hledání) se ukládá do `usage_records` a počítá do měsíčních limitů.
  Embeddingy dotazů z nástrojů agentů se účtují do rozpočtu běhu (`ToolContext.record_usage`).
- Nástroje vidí jen báze přiřazené k roomu (`ToolContext.room_id`). `kb_*` pracují s typy
  `documents`/`vector`, `memory_*` jen s `memory`.
- Synchronizované zdroje (`knowledge/sync.py`, tabulka `kb_sources`): konektor (`folder`, `web`, `rss`, `gdrive`)
  vrátí seznam `Item(key, name, version, fetch)`; `_apply` porovná s dokumenty zdroje (`KBDocument.source_id/
  source_key`, verze v `meta.source_version`), stáhne jen nové/změněné, uloží soubor a zařadí indexování,
  chybějící smaže. `SyncManager` hlídá jeden běh na zdroj a každou minutu spouští zdroje s `next_sync_at`.
  HTTP jde přes `http_get()` s ručním sledováním přesměrování (kontrola privátních adres, limit velikosti).
  Google OAuth: `oauth/start` podepíše `state` (`security.sign_value`, 15 min, vázaný na uživatele),
  callback vymění kód za refresh token (šifrovaně v `KBSource.secret`).

## MCP

- `McpServer` (tabulka `mcp_servers`): transport `stdio`/`http`, příkaz a argumenty nebo URL, šifrované
  `secrets_enc` (`{"env", "headers"}`), `approval_default`, `tool_overrides` a `tools_cache`
  (poslední načtený seznam nástrojů).
- `Agent.mcp`: `[{"server_id", "tools": null | [...]}]`. `null` znamená všechny nástroje.
- `mcp/client.py`, `McpManager`: jedno dlouhodobé spojení na server (task drží `mcp.Client`,
  u stdio běží podproces). Startuje líně při prvním volání, po chybě se zahodí a znovu připojí,
  při změně konfigurace (`config_signature`) se restartuje. Stderr serveru jde do `data/mcp/<id>/stderr.log`.
- `mcp/tools.py`, `agent_mcp_tools()`: při startu běhu z `tools_cache` vzniknou instance `McpTool`
  (název `mcp_<slug>_<tool>`, max. 64 znaků). Engine s nimi zachází jako s ostatními nástroji
  (schvalování, události, chyby).
- Podproces dostane jen výchozí bezpečné prostředí SDK, pár propouštěných proměnných (cache, proxy, CA)
  a proměnné ze serveru. API klíče aplikace ne.

## Uživatelé a oprávnění

- `access.py`: role = seznam pravidel `{area, scope: all|selected, ids, level: view|use|edit}`; `Principal`
  počítá nejvyšší úroveň pro položku. Zakládání nových položek vyžaduje pravidlo se `scope: all`.
- `api/auth.py`: `current()` přečte cookie (podepsaná, `uid` + `session_version`) nebo hlavičku
  `Authorization: Bearer as_…` (tabulka `api_tokens`, jen SHA-256) a vrátí Principal. Token smí totéž
  co jeho uživatel.
- `api/guards.py`: přístup k roomu, konverzaci (autor s úrovní „use“, nebo editor roomu) a běhu.
- Běh patří uživateli (`Run.user_id`): jeho měsíční limit (role/uživatel) se přidává k rozpočtu,
  `run_usage.user_id` dává rozpis útraty po uživatelích. Plány běží jako jejich autor a odmítnou se
  spustit, když autor ztratí přístup.

## Bezpečnostní hranice

- Nástroje pro soubory jsou omezené na `data/workspaces/<room_id>/` (`safe_path`).
- `fetch_url` kontroluje každý redirect proti privátním a lokálním IP.
- `run_python` dostává minimální prostředí (žádné API klíče), má timeout a ve výchozím stavu
  vyžaduje schválení.
- Workspace soubory se stahují jako příloha (`Content-Disposition: attachment`), takže HTML
  od agentů nikdy nepoběží v originu aplikace.

## Databáze a migrace

SQLite (WAL) v `data/agent_studio.db`. Migrace Alembic se spouští automaticky při startu.
Po změně `models.py`:

```bash
cd backend
../.venv/bin/alembic revision --autogenerate -m "popis změny"
```

Vygenerovaný soubor zkontroluj a commitni. SQLite potřebuje `render_as_batch`, ten je zapnutý.
