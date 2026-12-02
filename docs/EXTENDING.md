# Rozšiřování

Systém je postavený na třech registrech (`backend/app/plugins.py`): **nástroje**, **poskytovatelé**
a **strategie**. Zabudované jsou v `backend/app/...`, vlastní můžeš dávat do `plugins/*.py`
(soubory začínající `_` se ignorují). Po restartu se objeví v UI.

Vzor najdeš v [`plugins/_example_plugin.py`](../plugins/_example_plugin.py). Zkopíruj ho třeba jako
`plugins/moje_nastroje.py`.

## Nový nástroj

```python
from typing import Any
from app.plugins import register_tool
from app.tools.base import Tool, ToolContext, ToolError, safe_path


@register_tool
class CreateInvoice(Tool):
    name = "create_invoice"                      # unikátní, a-z0-9_
    description = "Vytvoří fakturu v systému X."  # vidí ji model: piš jasně, k čemu nástroj je
    label = {"cs": "Vytvořit fakturu", "en": "Create invoice"}
    requires_approval_default = True             # akce s dopadem ven → schvalovat
    parameters = {                               # JSON Schema argumentů
        "type": "object",
        "properties": {"customer": {"type": "string"}, "amount": {"type": "number"}},
        "required": ["customer", "amount"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        # ctx.workspace = pracovní složka roomu, ctx.agent_name, ctx.run_id ...
        if args["amount"] <= 0:
            raise ToolError("Amount must be positive")   # vrátí se modelu jako chyba
        return "Invoice 2026-001 created"
```

Tipy:
- Vracej text (nebo JSON string). Dlouhé výstupy zkrať pomocí `truncate()` z `app.tools.base`.
- Pro práci se soubory používej `safe_path(ctx.workspace, path)`.
- Tajné údaje pro nástroj čti z proměnných prostředí (`.env`) nebo si přidej vlastní nastavení.

## Nový poskytovatel modelů

Implementuj `Provider.chat()`: převeď `req.messages` na formát poskytovatele, streamuj text přes
`cb.on_text` a vrať `ChatResponse` s textem, `tool_calls`, `usage` a `stop_reason`
(`end` / `tool_use` / `max_tokens` / `refusal`).

```python
from app.plugins import register_provider
from app.providers.base import ChatMessage, ChatRequest, ChatResponse, ParamSpec, Provider, StreamCallbacks, Usage


@register_provider
class MyProvider(Provider):
    id = "my_provider"
    label = "Můj poskytovatel"
    models = ["model-a", "model-b"]          # návrhy v editoru
    env_var = "MY_PROVIDER_API_KEY"          # záložní klíč z prostředí
    params = [ParamSpec("temperature", "number", None, min=0, max=1)]

    async def chat(self, req: ChatRequest, cb: StreamCallbacks) -> ChatResponse:
        ...
```

Pokud poskytovatel vrací data, která musí dostat zpět beze změny (podpisy, reasoning), ulož je
do `ChatMessage.raw = {"provider": self.id, "data": ...}` a v `to_native` je použij. Přidej i ceny
do `app/pricing.py` nebo je doplň v Nastavení.

Pokud poskytovatel mluví OpenAI-kompatibilním API, nemusíš psát nic: stačí klíč s Base URL.

## Nový embedding model / poskytovatel

```python
from app.embeddings.base import Embedder, EmbeddingResult
from app.plugins import register_embedder


@register_embedder
class MyEmbedder(Embedder):
    id = "my_embedder"            # stejné id použij u API klíče
    label = "Můj embedding"
    models = ["my-embed-1"]
    env_var = "MY_EMBEDDER_API_KEY"
    batch_size = 32

    async def embed(self, texts, model, input_type, api_key, base_url) -> EmbeddingResult:
        # input_type je "document" (indexování) nebo "query" (hledání)
        vectors = ...                 # list[list[float]] ve stejném pořadí jako texts
        return EmbeddingResult(vectors, tokens=...)
```

Objeví se ve výběru u RAG prostoru i v dialogu API klíčů. Cenu doplň do `app/pricing.py` nebo v Nastavení.
Pro modely na OpenAI-kompatibilním `/v1/embeddings` (Ollama, LM Studio…) nic psát nemusíš.

## Nová strategie spolupráce

```python
from app.engine.agent_loop import run_agent
from app.engine.strategies.base import RoomPlan, Strategy, StrategyError
from app.plugins import register_strategy
from app.providers.base import ChatMessage, ParamSpec


@register_strategy
class VoteStrategy(Strategy):
    id = "vote"
    uses_lead = True
    label = {"cs": "Hlasování", "en": "Vote"}
    description = {"cs": "Každý navrhne řešení, hlavní agent vybere nejlepší.", "en": "..."}
    options = [ParamSpec("candidates", "number", 3, min=2, max=10)]   # ctx.options["candidates"]

    async def run(self, ctx, plan: RoomPlan, history, user_text):
        proposals = [
            await run_agent(ctx, m, [*history, ChatMessage(role="user", text=user_text)])
            for m in plan.members
        ]
        ...
        return final_text, plan.lead.id
```

`run_agent()` se postará o streamování, nástroje, schvalování, limity i události pro UI.
Pro paralelní práci použij `asyncio.gather(...)`. Delegování jako nástroj ukazuje
`engine/strategies/manager.py` (`DelegateTool`).

## Změny datového modelu

1. Uprav `backend/app/models.py`.
2. `cd backend && ../.venv/bin/alembic revision --autogenerate -m "co se mění"`
3. Zkontroluj migraci v `backend/migrations/versions/` a spusť testy.

## Frontend

- Texty: `frontend/src/lib/i18n.tsx`. Klíč přidej do `cs`, TypeScript si pak vynutí i `en`.
- API klient a typy: `frontend/src/lib/api.ts`.
- Časová osa běhu (zpracování událostí): `frontend/src/lib/timeline.ts`.
- Nástroje, poskytovatelé a strategie z pluginů se v UI objeví automaticky přes `/api/meta`.
  Parametry poskytovatele (`ParamSpec`) se vykreslí jako formulář.
