# Agent Studio Tester

Malá samostatná aplikace pro testování Agent Studia přes jeho API. Zadáš adresu Agent Studia a **API klíč**
vygenerovaný v Agent Studiu (Můj účet → API klíče), vybereš skupiny scénářů a spustíš je. Výsledky
(stav, hlášení, průběh a všechna volání API) se průběžně ukazují a zůstávají v historii; z každého běhu
jde otevřít report a vyexportovat ho do CSV.

Testy běží **s právy uživatele, kterému klíč patří**. Kde uživatel něco smí, scénář to vyzkouší; kde ne,
ověří, že to API odmítne – takže stejné scénáře s klíči různých rolí kontrolují i oprávnění. Vše, co testy
vytvoří, má v názvu `[tester]` a po scénáři se smaže. Používá se offline demo model, takže testy nic nestojí.

## Skupiny

| Skupina | Co ověřuje |
|---|---|
| Základní kontrola | aplikace běží, klíč platí, katalog poskytovatelů/nástrojů/strategií, neplatný klíč neprojde |
| Oprávnění API klíče | vytváření a čtení podle práv, žádné přidávání si práv, vlastní API klíče (vytvoření, zrušení), API klíče za jiné uživatele, záznam aktivity |
| Roomy a agenti | CRUD roomu a agentů, verze agentů a obnova, export a import |
| Běhy a konverzace | zpráva → běh → SSE → odpověď, navazující zprávy, hodnocení a opakování, schválení nástroje (i v přehledu „Čeká na tebe“), otázka agenta, limit tokenů, room jen k použití, izolace konverzací |
| Strategie týmu | manažer s týmem, pipeline, diskuse, workflow s podmínkou, delegování do podřízeného roomu |
| Znalostní báze | nahrání a indexování, fulltext, RAG prostor a agent s `kb_search`, paměť, hledání napříč aplikací |
| Úkoly | úkol od zadání přes kontrolu (vrácení s poznámkou) po schválení, filtry, viditelnost jen vlastních roomů, úkol pro více roomů, odložení termínu s historií |
| Integrace | JSON výstup podle schématu, webhook roomu a callback (podpis HMAC), připojení k API (ukázkové API testeru) a bezpečné cesty k databázím, chatovací kanály – tester hraje Slack (podpis HMAC) a Discord (vlastní klíč Ed25519): propojení účtu, blokace manipulace, `úkol:`/`/ukol`, `souhrn`; u Teams (podepisuje jen Microsoft) ověří, že projde jen platný token Microsoftu |
| Plány a testovací sady | plán spuštěný ručně, příchozí webhook bez přihlášení, testovací sada se soudcem |
| Správa | zálohy (bez obnovy) a nastavení; bez práv ověří odmítnutí |

## Budovy

Tester testuje jednu budovu: do adresy Agent Studia zadej i ji (`http://localhost:8000/b/obchod`) a API
klíč vygeneruj v té budově. Bez `/b/…` testuje hlavní budovu. Testy testeru běží v samostatné, ne-důvěryhodné
budově.

## Spuštění

```bash
# s Dockerem (vedle Agent Studia): http://localhost:8100
docker compose --profile tester up -d --build

# bez Dockeru (z tester/)
../.venv/bin/pip install -r requirements.txt
TESTER_TARGET=http://localhost:8000 ../.venv/bin/uvicorn tester.main:app --port 8100

# z příkazové řádky / CI (exit code 0 = nic neselhalo)
../.venv/bin/python -m tester.cli --target http://localhost:8000 --token as_… --serve [--groups smoke,runs] [-v]
```

**Adresa testeru pro webhooky** je adresa, na které Agent Studio dosáhne na tester (v Dockeru
`http://tester:8100`, lokálně `http://localhost:8100`). Bez ní selže jen scénář s webhooky.

API klíč je v paměti; s volbou „Zapamatovat“ se uloží šifrovaně do `tester/data/` (klíč k šifrování je
tamtéž). Tester poslouchá jen na `127.0.0.1`.

## Report a export

U dokončeného běhu tlačítko **Report** otevře:

- **Souhrn podle skupin** – kolik scénářů ve skupině prošlo, selhalo, skončilo chybou nebo se přeskočilo,
  počet volání API a čas, s řádkem Celkem.
- **Kompletní** – navíc všechny scénáře (výsledek, hlášení, počet volání, čas), **testovaná API** (každý
  endpoint s počtem volání, HTTP stavy, průměrným a nejdelším časem a scénáři, které ho volaly; id v cestě
  jsou sloučená do `{id}`) a seznam všech volání. Filtr textem a volba „Jen problémy“.

**Exportovat CSV**: souhrn podle skupin, všechny scénáře, testovaná API nebo všechna volání. Soubor má
UTF-8 s BOM, oddělovač `;` (český Excel) nebo `,`. Přes API: `GET /api/runs/<id>/report` (JSON) a
`GET /api/runs/<id>/export.csv?kind=groups|scenarios|endpoints|calls&delimiter=;`.

## Nový scénář

```python
# tester/scenarios/<soubor>.py
from ..framework import T, scenario


@scenario("runs", "my_case", {"cs": "Můj případ", "en": "My case"})
async def my_case(t: T):
    room = await t.room("Můj room", members=1)  # smaže se po scénáři
    result = await t.run(room["id"], "Zadání")  # {run, events, answer, conversation_id}
    t.check(result["run"]["status"] == "completed", "běh doběhl")
```

`t.api` volá API jako uživatel klíče (každé volání se zaznamená), `t.can(area, level, id)` zrcadlí
oprávnění, `t.status(resp, 200)` / `t.check(...)` jsou aserce, `t.skip(...)` přeskočí, `t.inbox()` dá URL
pro příjem webhooků a `inbox.wait(...)` na ně počká.

## Testy testeru

`tests/test_e2e.py` spustí skutečné Agent Studio (dočasná data) a proti němu všechny skupiny:
`../.venv/bin/python -m pytest -q tests` (z `tester/`).
