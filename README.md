# Agent Studio

**A self-hosted multi-agent platform** – agents (role + model + tools) work in rooms (teams) with a strategy:
single agent, manager + team, pipeline, discussion or a drawn workflow. Runs on my homelab behind SSO; all models
go through an LLM gateway with per-app budgets. Part of my **[homelab](https://github.com/JohnythyRed/homelab)**;
the MCP servers it uses are in **[mcp-servers](https://github.com/JohnythyRed/mcp-servers)**.

FastAPI + SQLAlchemy/Alembic (SQLite per building), React + TypeScript (Vite), Docker, ~250 backend tests.
Deployed by Gitea Actions on every push.

## Highlights

- **Buildings** – isolated spaces (own database, files, keys, users) for different teams or clients.
- **Live runs** – streamed text, reasoning, tool calls and nested delegation, with cost per run, agent and model.
- **Human in the loop** – risky tools wait for approval (globally, per room, per agent, per tool; or by a regex on
  the arguments, e.g. anything that looks like an order, payment or login).
- **Model routing** – a cheaper model for tool results, a stronger fallback after tool errors or a failed critic
  review; budgets per run, room and month with an 80 % warning.
- **MCP client** (stdio and HTTP) with per-tool enable/approval overrides, OpenAPI connectors (an agent gets tools
  straight from a REST API description), custom tools without code, Python sandbox without network.
- **Knowledge** – documents (full text), RAG spaces (embeddings + hybrid search, contextual chunks), agent memory.
- **Self-learning web automation ("web atlas")** – [`backend/app/atlas.py`](backend/app/atlas.py),
  [`backend/app/tools/atlas.py`](backend/app/tools/atlas.py):
  1. an *explorer* agent walks a site in a shared Chromium (Playwright MCP) and stores pages, elements and 2–4
     locators per element (role + name, test id, attribute, text/CSS);
  2. a *builder* agent turns the atlas into a script with a test; scripts run without any AI model;
  3. when a scheduled script fails, a *repairer* agent is started, fixes the locators, re-tests and deploys a new
     version (diff kept, script versions committed to Git);
  4. logins, CAPTCHAs, orders and payments are always handed to a human via a noVNC link.
- **Evals, versions, audit log, trash, webhooks, OIDC single sign-on** (PKCE, existing accounts only –
  [`backend/app/api/sso.py`](backend/app/api/sso.py)).
- **Business room templates** for small companies (offers, invoices, leads, support, procurement) using Czech public
  registers (ARES, business register, insolvency) and open data.

> Designed, operated and tested by me; code written together with an AI coding agent (Claude Code) from my
> specifications and reviewed by me. The detailed documentation below is in Czech.

---


## Dokumentace (česky)

Lokální multiagentní platforma s webovým rozhraním. Skládáš si **agenty** (role + model + nástroje)
do **roomů** (týmů), které spolupracují podle zvolené strategie. Funguje s Claude, GPT, Gemini
a se vším, co mluví OpenAI-kompatibilním API (Ollama, OpenRouter, Groq, Mistral, DeepSeek, xAI…).

## Co umí

- **Agenti patří do roomů.** Každý room začíná s agentem **Manažer**, který vede tým a nejde smazat.
  Další agenty vytvoříš přímo v roomu (prázdné nebo ze šablony: výzkumník, programátor, kritik,
  copywriter) a můžeš je **kopírovat mezi roomy**. Každý agent má vlastní instrukce, model
  a poskytovatele, nástroje, parametry modelu (effort, teplota…) a volitelně vlastní API klíč.
- **Roomy** s pěti strategiemi:

  | Strategie | Jak funguje |
  |---|---|
  | Jeden agent | Odpovídá hlavní agent se svými nástroji. |
  | Manažer + tým | Hlavní agent rozdělí práci a deleguje ji členům, i paralelně. Pak složí výsledek. |
  | Pipeline | Členové pracují postupně, každý navazuje na výstup předchozího. |
  | Diskuse | Členové se v N kolech střídají a reagují na sebe. Hlavní agent shrne závěr. |
  | Workflow | Vlastní postup nakreslený v editoru (tlačítko „Workflow“ v roomu): kroky agentů, podmínky (text / regex / agent ANO-NE), paralelní větve se spojením a schválení člověkem. |

- **Živý průběh**: streamování textu, uvažování modelu, volání nástrojů a vnořené delegování.
  Vidíš, kdo právě pracuje a kolik to stojí.
- **Schvalování akcí**: rizikové nástroje (zápis souborů, spouštění Pythonu) čekají na tvé povolení.
  Zapíná a vypíná se globálně, pro room, pro agenta a nástroj, i za běhu.
- **Limity a náklady**: cena a tokeny na jeden běh (globálně i pro room) a měsíční strop, varování při
  80 % limitu. Rozpis spotřeby podle roomů, agentů, modelů (i pro jednotlivý běh – klikni na cenu) a
  upravitelný ceník.
- **Levnější a silnější model u agenta** (volitelné): levnější model zpracovává výsledky nástrojů,
  finální odpověď píše vždy hlavní model; silnější záložní model převezme práci po N chybách nástrojů,
  po vyčerpání části limitu kroků nebo když kritik odpověď neschválí.
- **Znalostní báze** přiřazené k roomům: dokumenty (fulltext), RAG prostory (embeddingy + hybridní
  hledání, volitelně kontextové úseky) a paměť agentů. Viz [Znalostní báze](#znalostní-báze).
- **MCP servery**: agenti můžou používat nástroje libovolného MCP serveru (GitHub, soubory, prohlížeč,
  databáze…), lokálního (stdio) i vzdáleného (HTTP). Viz [MCP servery](#mcp-servery).
- **Přílohy ve zprávě**: obrázky, PDF a dokumenty (tlačítko, přetažení, vložení ze schránky). Obrázky
  a PDF dostane model nativně – stačí model, který umí obraz (Claude, GPT-4o+/5, Gemini).
- **Prohlížeč pro agenty**: nástroje `browser_open`, `browser_click`, `browser_type`, `browser_read` a
  `browser_screenshot` ovládají skutečný (headless) Chromium – stránky s JavaScriptem, formuláře,
  přihlášení v rámci úkolu. Každý běh má vlastní izolovaný prohlížeč, který se na konci zavře; adresy
  počítače a místní sítě jsou blokované pro všechny požadavky stránky. Klikání a vyplňování ve výchozím
  stavu čeká na schválení. Snímky obrazovky se ukládají do souborů roomu. Mimo Docker:
  `.venv/bin/playwright install chromium`.
- **Doplňující otázky**: nástroj `ask_user` – agent se zeptá na upřesnění zadání a počká na odpověď.
- **Výstupní dokumenty**: nástroje `create_document` (Markdown → DOCX / PDF / HTML / MD) a
  `create_spreadsheet` (XLSX / CSV). Soubory, které běh vytvořil, se ukážou pod odpovědí s náhledem
  (obrázky, PDF, Markdown, HTML, tabulky, Word) a jdou stáhnout.
- **Kontrola kvality**: kritik z týmu posoudí každou odpověď podle svých kritérií a tým ji přepracuje,
  dokud neprojde (nastavitelný min./max. počet kol). Kritika jde vygenerovat přímo ze zadání
  (nastavení roomu → Kontrola kvality).
- **Hierarchie roomů**: room může mít nadřazený room (libovolně hluboký strom). Agent nadřazeného roomu
  s nástrojem `delegate_to_room` předá úkol podřízenému roomu a počká na výsledek – jen shora dolů a jen
  agenti, kterým ten nástroj zapneš. Běh podřízeného roomu má vlastní konverzaci a jde z průběhu otevřít.
- **Šablony a export/import**: připravené týmy (výzkum a report, vývoj, copywriting, brainstorming),
  vlastní šablony (nastavení roomu → Uložit jako šablonu, ukládají se do `data/templates/`) a export
  roomu do JSON (bez API klíčů; znalostní báze a MCP servery se při importu spárují podle názvu).
- **Plány a webhooky**: room se spustí sám – denně, ve vybrané dny, po intervalu, ručně, nebo
  požadavkem `POST /api/hooks/<plán>/<tajný token>` z jiné aplikace (tělo požadavku dostane tým jako data).
  U každého plánu zvolíš „pokaždé nová konverzace“ nebo „jedna průběžná“ a jestli běží bez schvalování.
- **Notifikace v prohlížeči** (Nastavení): upozornění na čekající schválení, otázku agenta a dokončený
  běh ze všech roomů, i když máš aplikaci na jiné kartě.
- **Hodnocení a porovnání běhů**: odpověď ohodnotíš hvězdičkami (s poznámkou), „Spustit znovu“ zopakuje
  zadání v nové konverzaci se stejným kontextem a „K porovnání“ přidá běh na stránku **Porovnání** –
  odpovědi vedle sebe s modely, cenou, tokeny, dobou a hodnocením.
- **Verze agentů**: každá změna nastavení agenta se uloží jako nová verze (kdo a kdy). V týmu
  tlačítko „Verze“ ukáže historii s rozdíly (např. řádky promptu) a starší verzi jde obnovit. Běh si
  pamatuje, s jakými verzemi agentů běžel, a porovnání běhů je ukazuje.
- **Verze pokojů, vlastních nástrojů a šablon**: stejná historie s rozdíly a obnovením má i nastavení pokoje
  (Nastavení pokoje → Další akce → Historie nastavení; agenti mají svou vlastní), vlastní nástroj (odznak „vN“
  v jeho dialogu; tajné hodnoty se neverzují) a uložená šablona (odznak verze v galerii šablon). Šablonu jde
  **aktualizovat z pokoje** (Další akce → Aktualizovat šablonu) – vznikne nová verze, předchozí zůstane v historii.
- **Testovací sady (evals)**: v roomu tlačítko „Testy“ – sada úkolů s očekávanou odpovědí, kritérii
  a automatickými kontrolami (obsahuje / neobsahuje / regex / JSON schéma / max. cena a tokeny).
  Každý případ běží jako normální běh, odpověď navíc ohodnotí model (0–10). Historie výsledků ukáže,
  co nově prošlo nebo selhalo – ideální po změně promptu nebo modelu.
- **API klíče** pro každý room nebo agenta, uložené šifrovaně (viz [Bezpečnost](#bezpečnost-a-api-klíče)).
- **Demo režim** bez API klíče: vyzkoušíš celý tok zdarma.
- **Čeština a angličtina** s přepínáním, světlý i tmavý vzhled.
- **Pluginy**: nové nástroje, poskytovatele i strategie přidáš jedním souborem (viz [docs/EXTENDING.md](docs/EXTENDING.md)).

## Rychlý start

> Podrobný návod krok za krokem pro notebook s Windows: **[docs/SPUSTENI.md](docs/SPUSTENI.md)**.

### Varianta A: Docker (doporučeno)

Potřebuješ [Docker Desktop](https://www.docker.com/products/docker-desktop/).

```bash
git clone https://github.com/<tvuj-ucet>/agent-studio.git
cd agent-studio
docker compose up -d --build
```

Otevři **http://localhost:8000**. Data (databáze, šifrovací klíč, pracovní složky agentů) se ukládají
do složky `./data`.

Aktualizace: `git pull && docker compose up -d --build`.

### Varianta B: bez Dockeru

Potřebuješ Python 3.12+ a Node.js 20+.

- **Windows:** `powershell -ExecutionPolicy Bypass -File scripts\start.ps1`
- **Linux/macOS:** `./scripts/start.sh`

Po `git pull` spusť skript s proměnnou `REBUILD=1`, aby se znovu sestavilo webové rozhraní.

### Vývoj

`./scripts/dev.sh` spustí backend s auto-reloadem na :8000 a Vite na **http://localhost:5173**.

## První kroky

1. Nastav si heslo (aplikace je pro jednoho uživatele a poslouchá jen na `127.0.0.1`).
2. **Rooms → Vytvořit demo tým** a zadej úkol. Uvidíš delegování, nástroje i schvalování.
3. **API klíče → Přidat klíč.** Kde klíče získat:
   - Anthropic (Claude): <https://console.anthropic.com> → Settings → API Keys
   - OpenAI: <https://platform.openai.com/api-keys>
   - Google Gemini: <https://aistudio.google.com/apikey>
   - Voyage AI (embeddingy): <https://dashboard.voyageai.com>
4. **Rooms → Nový room**: zadej název, strategii a limity. Room rovnou dostane manažera.
   Vlastní API klíče roomu přidáš pak v jeho nastavení.
5. **Tým** (tlačítko v hlavičce roomu, nebo rovnou tužka na kartě roomu v přehledu Rooms): uprav manažera
   (třeba model `claude-opus-5-5`) a přidej agenty.
   Agenta z jiného roomu převezmeš tlačítkem **Převzít z jiného roomu**, opačným směrem funguje
   **Kopírovat do roomu…**. Kopie jsou nezávislé, takže úprava jedné nemění druhou.
   Pořadí agentů v týmu určuje, kdo je na řadě u pipeline a diskuse – změníš ho přetažením v seznamu
   (manažer zůstává první; na telefonu šipkami).
   **Nástroje agenta**: pole pro hledání, přiřazené nástroje jsou nahoře, od dvou přiřazených jde nastavit
   schvalování pro všechny najednou (vpravo u nadpisu). Tužka u nástroje otevře jeho detail – popis a
   parametry tak, jak je vidí model – a můžeš je pro tohoto agenta přepsat (kód ani bezpečnostní pravidla
   nástroje se nemění; úprava se ukládá s agentem a má verze).

### API klíče roomů a globální klíče

- **Klíče roomu** přidáš v nastavení roomu (ikona ozubeného kola). Patří jen tomu roomu, ostatní roomy
  je nevidí a **smažou se spolu s roomem**.
- **Globální klíče** (sekce API klíče) používají znalostní báze (embeddingy, kontextové úseky)
  a roomy, které pro daného poskytovatele vlastní klíč nemají.
- Nový room a noví agenti dostanou model poskytovatele, ke kterému je k dispozici klíč
  (v pořadí Claude → OpenAI → Gemini), jinak demo.

Který klíč agent použije:

1. klíč vybraný přímo u agenta (z jeho roomu nebo globální),
2. jinak klíč roomu pro daného poskytovatele (výchozí, jinak nejstarší),
3. jinak globální klíč (výchozí, jinak nejstarší),
4. jinak proměnná prostředí (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`, `VOYAGE_API_KEY`).

Při kopírování agenta do jiného roomu se vybraný klíč zdrojového roomu nepřenáší. Kopie použije
klíče cílového roomu.

## Znalostní báze

Sekce **Znalosti**. Báze se přiřazují k **roomu**. Agent k nim ale přistupuje jen přes nástroje,
které mu povolíš v editoru agenta (Room → Tým). Bez nich bázi nevidí.

| Typ | K čemu | Hledání | Nástroje agenta |
|---|---|---|---|
| **Dokumenty** | Nahrané soubory bez vektorů, zdarma | Fulltext (BM25, bez diakritiky, toleruje koncovky) | `kb_list`, `kb_search`, `kb_read` |
| **RAG prostor** | Soubory rozdělené na úseky a vektorizované embedding modelem | Hybridní: význam (vektory) + slova (fulltext), spojené přes RRF | `kb_list`, `kb_search`, `kb_read` |
| **Paměť agentů** | Poznámky, které si agenti ukládají sami a najdou v dalších konverzacích | Hybridní, nebo jen fulltext (bez embeddingů) | `memory_save`, `memory_search`, `memory_forget` |

- **Formáty:** PDF (s textovou vrstvou, OCR není), DOCX, TXT/MD, HTML, CSV, max 50 MB na soubor.
  Zpracování běží na pozadí s ukazatelem průběhu. Stejný soubor se podle otisku nenahraje dvakrát.
- **Embedding modely:** OpenAI, Google Gemini, Voyage AI (doporučuje ho Anthropic) a OpenAI-kompatibilní
  API, třeba lokální **Ollama** (`bge-m3` je dobrý vícejazyčný model pro češtinu). Pro vyzkoušení je tu
  i offline **Demo**. Model je pevně svázaný s prostorem. Po jeho změně (nebo změně dělení na úseky)
  UI ukáže „zastaralé“ a nabídne **Přeindexovat**.
- **Kontextové úseky** (volitelné, jen u RAG): LLM ke každému úseku připíše krátký kontext z celého
  dokumentu („úsek z nájemní smlouvy XY, článek 8…“) a ten se indexuje spolu s textem. Výrazně to zlepšuje
  vyhledávání. Stojí jedno volání modelu na úsek při indexování. Dokument se cachuje, takže s levným
  modelem (třeba `claude-haiku-5-5`) to vychází levně.
- **Paměť je oddělená od dokumentů.** Agent s nástroji `memory_*` si pamatuje mezi konverzacemi. Agent bez
  nich je jednorázový. Room bez paměťové báze si nepamatuje nic. Vzpomínky můžeš ručně prohlížet,
  přidávat, upravovat i mazat. `memory_forget` ve výchozím stavu vyžaduje schválení.
- **Testovací hledání** u každé báze ukáže nalezené úseky, skóre a jestli se našly podle slov nebo významu.
- Cena embeddingů a kontextových úseků se započítává do měsíčního limitu a statistik.
  Indexování se při dosažení měsíčního limitu zastaví.
- Vektory jsou v SQLite (rozšíření sqlite-vec) ve stejném souboru jako zbytek dat, takže záloha je
  pořád jen složka `data/`. Pohodlně to stačí na stovky tisíc úseků. Bez sqlite-vec se automaticky
  použije pomalejší výpočet v numpy.

### Synchronizované zdroje

Záložka **Zdroje** u báze dokumentů nebo RAG prostoru stahuje dokumenty automaticky (ručně nebo
každých 15 min – týden). Nové a změněné položky se zaindexují, nezměněné se přeskočí (podle data změny,
u webu podle otisku obsahu) a ty, které ze zdroje zmizely, se smažou (dá se vypnout).

| Zdroj | Co stáhne |
|---|---|
| **Složka na disku** | Podporované soubory ze složky (volitelně podsložky a masky `*.md`). Povolená je jen `data/sync/` a složky z `AGENT_STUDIO_SYNC_ROOTS` (v Dockeru je připoj jako volume, třeba `- ~/Dokumenty/manualy:/sync/manualy:ro` a `AGENT_STUDIO_SYNC_ROOTS=["/sync"]`). |
| **Webové stránky** | Seznam URL, stránky ze sitemap (i vnořených) a volitelně odkazy z uvedených stránek na stejné doméně a cestě. |
| **RSS / Atom** | Články kanálu jako Markdown, nebo celé stránky článků. |
| **Google Drive** | Soubory ze složky (i podsložek). Dokumenty Google jako Markdown, tabulky jako CSV, prezentace jako text. Přihlášení přes OAuth – průvodce nastavením je přímo v dialogu (projekt v Google Cloud, Drive API, OAuth klient s redirect URI `…/api/kb/oauth/google/callback`). Přístup je jen pro čtení, secret i refresh token jsou uložené šifrovaně. |

Stahování z localhostu nebo místní sítě (např. interní wiki) smí nastavit jen ten, kdo má oprávnění
spravovat nastavení aplikace.

## Připojení k API a databázím

Sekce **Připojení** napojí agenty na jiné systémy – bez programování:

- **API (OpenAPI/Swagger):** zadáš adresu popisu API (např. `…/openapi.json`) nebo nahraješ soubor a přihlášení
  (Bearer token, klíč v hlavičce nebo URL, jméno a heslo – uloží se šifrovaně). Každá operace API se stane
  nástrojem agenta (`api_<název>_<operace>`). Operace jde jednotlivě vypnout; ty, které mění data
  (POST/PUT/PATCH/DELETE), ve výchozím stavu čekají na schválení. Volání se dá rovnou vyzkoušet.
- **Databáze (PostgreSQL, MySQL/MariaDB, SQLite):** agent dostane nástroje `db_<název>_schema` (tabulky a sloupce)
  a `db_<název>_query` (SQL dotaz, výsledek jako tabulka, volitelně uložený jako CSV pro grafy). Jen čtení,
  hlídané třikrát: povolený je jediný čtecí dotaz (SELECT/WITH/SHOW/EXPLAIN), spojení je otevřené jen pro
  čtení a každý dotaz má limit řádků a času. Přesto doporučujeme databázového uživatele jen s právem čtení.
  SQLite soubory musí ležet v `data/sync` (nebo složkách z `AGENT_STUDIO_SYNC_ROOTS`).
- Agentovi připojení zapneš v editoru agenta (sekce Připojení). Oprávnění **Připojení (API a databáze)**
  určuje, kdo je vidí a spravuje; adresy na tomto počítači nebo v místní síti smí nastavit jen ten, kdo smí
  měnit nastavení aplikace.

## Vlastní nástroje (bez programování)

Stránka **Vlastní nástroje** vytvoří nástroj, který pak dostanou agenti v sekci Nástroje (označený „vlastní“; jeden
nástroj sdílí víc agentů, změna platí pro všechny od dalšího běhu, verze se počítají):

- **HTTP** – metoda, adresa (`https://api.firma.cz/zakaznici/{{id}}`), parametry, hlavičky, tělo (JSON / formulář /
  text) s `{{vstup}}`, volitelně výběr z JSON odpovědi (`data.items`), limit času a délky výsledku.
- **Python** – funkce `def run(args):` spouštěná **jen v sandboxu** (bez internetu, s limity, v pracovním adresáři
  pokoje); bez sandboxu nástroj nefunguje, nikdy neběží v aplikaci.
- **Vstupy** (text, číslo, celé číslo, ano/ne, seznam, výběr z možností, povinné) se před spuštěním ověří podle
  schématu – nic navíc neprojde. Tlačítko **Vyzkoušet** spustí uloženou verzi stejně jako agent.

Bezpečnost: server v adrese je pevný (vstupy jen do cesty, parametrů, hlaviček a těla, v adrese zakódované),
přesměrování se nesledují, proxy z prostředí se nepoužije, odpověď má strop. Připojení hlídá síťová vrstva, která
odmítne localhost, privátní, link-local i rezervované adresy **v okamžiku připojení** (žádné okno pro DNS
rebinding); místní síť povolí jen správce důvěryhodné budovy. Tajné hodnoty (`{{secret.token}}`) jsou šifrované,
API je nikdy nevrací a z výsledků i chybových hlášek se vymažou. Oprávnění: oblast `custom_tools` (zobrazit = smí
nástroj dát agentům, které upravuje; upravovat = měnit). Export pokoje nese nástroje podle názvu.

## MCP servery

Sekce **MCP**. [Model Context Protocol](https://modelcontextprotocol.io) je standard, přes který jde agentům
připojit hotové nástroje bez psaní pluginů.

1. **MCP → Přidat server.** Vyber předvolbu (Filesystem, Fetch, Time, Git, Sequential thinking,
   Playwright, GitHub), nebo zadej vlastní:
   - **Lokální příkaz (stdio):** příkaz a argumenty, například `npx -y @modelcontextprotocol/server-filesystem /data/files`.
     Server poběží jako podproces aplikace.
   - **Vzdálený server (HTTP):** URL a hlavičky, typicky `Authorization: Bearer <token>`.
2. Po uložení se aplikace připojí a načte nástroje. Každý nástroj jde vypnout, nastavit mu schvalování
   a rovnou ho **vyzkoušet** s vlastními argumenty. U serveru je i **log** (stderr) pro ladění.
3. V **editoru agenta** (Room → Tým) zaškrtni server a zvol „Všechny nástroje“ (i ty, které server přidá později),
   nebo jen vybrané.

Dobré vědět:
- **Schvalování je ve výchozím stavu zapnuté.** MCP nástroj může dělat cokoli (mazat soubory, psát do
  GitHubu…). Vypnout ho jde pro celý server nebo pro jednotlivé nástroje. Platí i globální vypínač
  a vypínač roomu.
- **Proměnné prostředí a hlavičky** (tokeny) se ukládají šifrovaně a v UI už se nezobrazí. MCP procesy
  nedostanou API klíče aplikace, jen pár systémových proměnných a to, co nastavíš u serveru.
- Lokální servery se spouští při prvním použití a pak běží dál, takže další volání jsou rychlá.
  Po pádu se znovu připojí a po změně nastavení se restartují.
- **Docker:** obraz obsahuje `npx` (Node.js), `uvx` (uv) a `git`. Stažené balíčky se ukládají do
  `data/cache`. Cesty k souborům musí existovat **uvnitř kontejneru**. Složku z PC můžeš připojit
  v `docker-compose.yml` (např. `- ./moje-soubory:/data/files`).
- Názvy nástrojů pro model mají tvar `mcp_<server>_<nástroj>`.
- Přihlašování přes OAuth (některé vzdálené servery) zatím podporované není, jen tokeny v hlavičkách.

## Budovy a alfa prostředí

Aplikace se dělí na **budovy**. Každá budova je samostatné Agent Studio: vlastní patra, pokoje, agenti, úkoly,
znalosti, připojení, kanály, uživatelé s rolemi, aktivita i zálohy – a vlastní databáze i soubory. Budovy o sobě
nevědí a nic nesdílejí. Adresa budovy je `/b/<adresa>/…` (např. `/b/obchod/rooms`), API budovy
`/b/<adresa>/api/…`.

- **Jeden účet** = jedno přihlášení do všech budov, ve kterých je člověk členem; v každé má vlastní roli.
  Přepínač budov je v menu nahoře, po přihlášení se otevře poslední budova (seznam všech: `/?choose=1`).
- **Hlavní budova** jsou tvoje dosavadní data (zůstala, kde byla; jen složky pokojů se přesunuly do
  `data/workspaces/<id budovy>/`). Staré adresy bez `/b/…` (API, webhooky, odkazy) dál vedou do hlavní budovy.
- **Alfa prostředí** (`/alpha`, jen pro alfa administrátory): zakládání, úpravy, archivace a mazání budov,
  administrátoři budov, účty (i alfa administrátoři), limity budov (uživatelé, pokoje, měsíční útrata – platí
  nižší z limitu budovy a alfy), přehled využití a vlastní záznam aktivity. Alfa administrátor smí do každé
  budovy; každý jeho vstup se zapíše (v alfě i v aktivitě budovy).
- **Důvěryhodná budova** (přepínač v alfě): jen v ní smí její správci věci, které běží přímo na serveru –
  MCP servery spouštějící příkaz, připojení do místní sítě, kód mimo sandbox, sandbox s internetem, složky
  serveru pro synchronizaci (`AGENT_STUDIO_SYNC_ROOTS`). Hlavní budova je důvěryhodná, nové budovy ne.
- **Uživatelé v budově**: administrátor budovy přidá existující účet (podle jména) nebo založí nový s dočasným
  heslem. Jméno a heslo účtu, který je i v jiné budově, mění jen jeho majitel nebo alfa.
- **API klíče** patří vždy jedné budově: volej `/b/<adresa>/api/…` s klíčem z té budovy. Tester: do adresy
  Agent Studia zadej i budovu, např. `http://localhost:8000/b/obchod`.
- **ID**: budovy, pokoje, agenti, dokumenty, uživatelé, úkoly… mají svá ID; v rozhraní je u nich štítek „ID“,
  kliknutím se zkopíruje (na napojení jiných systémů přes API).
- Google Drive u jiné budovy než hlavní má adresu pro přihlášení `…/b/<adresa>/api/kb/oauth/google/callback`
  (zaregistruj ji u Googlu); webhooky a chatovací kanály ukazují svou adresu s budovou.

### Cvičná budova (tutoriál)

Každý uživatel si v rozcestníku budov může otevřít **vlastní cvičnou budovu** – pískoviště, kde si vše proklikne
nanečisto, než pustí agenty do ostrého provozu, a kam se může kdykoli vrátit:

- při prvním vstupu se založí s ukázkovými daty (dva týmy na patře, úkoly, šablona úkolu, proměnné, znalostní báze
  „Příručka“, sdílený prompt); běží jen **demo model** (žádné API klíče, nic se neplatí) a **bez internetu**
  (vyhledávání, stahování a prohlížeč jsou vypnuté);
- **bez správy aplikace**: role „Cvičení“ smí pokoje, úkoly, znalosti, prompty a šablony, ne uživatele, role, klíče,
  nastavení, MCP, připojení, vlastní nástroje ani zálohy; **přísné limity** (6 pokojů, 20 agentů, 60 úkolů,
  3 znalostní báze, 20 dokumentů, 3 plány);
- lišta nahoře: do kdy přístup platí, **„Dívej se jako“** (Cvičení / Operátor / Čtenář – uvidíte, co který uživatel
  smí), **Průvodce** se 7 kroky, které se odškrtávají samy, a **Začít znovu** (vrátí ukázková data).

V alfě (záložka **Cvičné budovy**) se nastaví, zda je mají všechny účty a na kolik dní od prvního vstupu; u
každého účtu jde konec **zkrátit / prodloužit**, přístup **odebrat** nebo **přidělit znovu** (nová doba od dalšího
vstupu). Po vypršení se cvičná budova sama smaže.

## Uživatelé, role a API

- **Uživatelé** (sekce Uživatelé): přihlašují se jménem a heslem. Zakládá je administrátor
  s dočasným heslem, které si uživatel při prvním přihlášení změní. Po aktualizaci ze starší verze
  je tvoje jméno `admin` a heslo zůstává.
- **Role** (sekce Role): každé oprávnění má tři části – *čeho se týká* (rooms a agenti, znalosti, MCP,
  API klíče modelů, šablony, útrata, nastavení, uživatelé, role) → *všech, nebo jen vybraných položek*
  → *prohlížet, nebo upravovat*. U roomů je navíc úroveň **používat** (spouštět room, vlastní
  konverzace). Připravené role: Administrátor, Editor, Operátor, Čtenář a Uživatel (jen chat, viz níže). Nikdo nemůže roli dát víc,
  než sám smí, a poslední administrátor nejde odebrat.
- **Konverzace** vidí jen jejich autor a editoři roomu. Klíče k modelům uživatelé nevidí, jen je
  použijí. Útrata se počítá i po uživatelích a role/uživatel může mít vlastní měsíční limit.
- **API klíče aplikace** (Můj účet → API klíče): klíč patří tobě a smí přesně to, co ty. Posílá se
  v hlavičce `Authorization: Bearer as_…`; ukáže se jen jednou, uloží se jen jeho otisk. Popis API:
  `http://localhost:8000/docs`.
- **Platnost klíče** zvolíš rychle (1 den, týden, měsíc, 3 měsíce, neomezeně) nebo vlastním datem. Klíč jde
  **ukončit předčasně** (ikona ⊘): přestane fungovat, ale zůstane v seznamu i s tím, kdo a kdy ho ukončil;
  smazání ho naopak ze seznamu odstraní. Nad seznamem je filtr podle názvu a stavu (platný / vypršel / ukončen).
- **API klíče za jiné uživatele** (Uživatelé → tužka u uživatele → Nový API klíč): administrátor může vždy,
  ostatní s oprávněním **API klíče za jiné uživatele** (pro všechny nebo vybrané uživatele). Klíč jedná za
  daného uživatele, proto ho jde vytvořit jen pro někoho, jehož oprávnění máš i ty – nikdo si tak klíčem
  nepřidá práva. U klíče se ukazuje, kdo ho vytvořil, a jde kdykoli zrušit.

```bash
curl http://localhost:8000/api/rooms -H "Authorization: Bearer as_…"
curl -X POST http://localhost:8000/api/rooms/<room>/conversations -H "Authorization: Bearer as_…" \
     -H "Content-Type: application/json" -d '{}'
curl -X POST http://localhost:8000/api/conversations/<konverzace>/messages -H "Authorization: Bearer as_…" \
     -H "Content-Type: application/json" -d '{"text": "Shrň novinky"}'
curl http://localhost:8000/api/runs/<běh> -H "Authorization: Bearer as_…"
```

### Uživatelský chat (role Uživatel)

Pro lidi, kteří agenty jen **používají** (nenavrhují pokoje, agenty ani nástroje), je jednoduché rozhraní
**`/chat`** (např. `https://…/b/<budova>/chat`): vlevo jen pokoj, ve kterém právě pracuješ, a jeho konverzace (jiný
pokoj vybereš rozbalovacím seznamem), vpravo chat s odpověďmi v Markdownu a živým průběhem. Nahoře se přepíná
organizace (budova), pokud jich máš víc. Funguje i na telefonu (konverzace v bočním panelu za tlačítkem ☰).

- **Jak někomu dát roli Uživatel**: Uživatelé → *Nový uživatel* (nebo tužka u existujícího) → role **Uživatel**.
  Po přihlášení skončí rovnou v `/chat`, menu návrháře neuvidí a API mu na všechno kromě chatu odpoví 403
  (`chat_only`). Smí jen chatovat s pokoji a schvalovat / odpovídat ve **vlastních** bězích.
- **Které pokoje**: vestavěná role Uživatel smí ve výchozím stavu používat všechny pokoje. Omezíš ji v sekci
  Role → Uživatel (tužka) → pravidlo *Pokoje a agenti → vybrané → používat*. Chceš-li pro různé lidi různé
  pokoje, vytvoř další roli a zapni u ní **Jen uživatelský chat** (jiné oblasti než pokoje se u takové role
  neuplatní a „upravovat“ znamená jen „používat“). Vestavěnou roli nejde smazat.
- **Přepínač Vývojář** (nahoře v chatu, pamatuje se u uživatele): vypnutý = jen odpovědi; zapnutý = každý krok
  běhu – který agent pracuje, delegování v pokojích Manažer + tým, volání nástrojů se vstupy a výstupy, tokeny,
  cena a čas. Schválení akcí a otázky agentů se ukazují přímo v chatu s tlačítky v obou režimech.
- **Administrátoři** mají v menu odkaz **Uživatelský chat** a z chatu odkaz **Zpět do návrháře**.

### Odesílání výsledků: webhooky a JSON výstup

- **Strukturovaný výstup** (nastavení roomu): finální odpověď je JSON podle JSON schématu, v API
  najdeš hodnotu v `run.output`.
- **Výstupní webhooky** (nastavení roomu): po skončení běhu (volitelně i při čekání na schválení
  nebo otázce agenta) room pošle POST s JSONem `{event, run, room, answer, output}`.
- **Callback u jednoho požadavku**: `POST /api/conversations/<id>/messages` přijímá `callback_url`
  a `callback_secret` – výsledek přijde na tuto adresu (na lokální síť jen pro editory roomu).
- Podpis: `X-AgentStudio-Signature: sha256=<HMAC-SHA256(tajemství, "<X-AgentStudio-Timestamp>.<tělo>")>`.

```python
import hashlib, hmac
def verify(secret: str, timestamp: str, body: bytes, signature: str) -> bool:
    expected = "sha256=" + hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)
```

## Bezpečnost a API klíče

- API klíče **nejde hashovat**. Hash je jednosměrný, takže klíč by pak nešlo poslat poskytovateli.
  Proto se **šifrují** (Fernet: AES-128-CBC + HMAC) hlavním klíčem v `data/secret.key`,
  případně v `AGENT_STUDIO_SECRET_KEY`.
- API nikdy nevrací celý klíč, jen nápovědu typu `sk-…a1b2`.
- **Zálohuj `data/secret.key`.** Bez něj uložené klíče nepůjdou přečíst.
- Hesla uživatelů jsou uložená jako scrypt hash a přihlášení drží podepsaná HttpOnly cookie. Změna
  hesla nebo vypnutí účtu ukončí všechna přihlášení uživatele.
- Oprávnění **MCP – upravovat** je prakticky administrátorské: stdio MCP server spouští příkaz na
  počítači, kde aplikace běží.
- Port je vystavený jen na `127.0.0.1`, takže z jiných zařízení v síti aplikace dostupná není.
- `fetch_url` blokuje adresy z lokální a privátní sítě. Agent si tak nemůže sáhnout na služby ve tvé síti.
- **Sandbox pro kód.** S `docker compose` běží kód agentů (`run_python`, `run_code` pro Python, Bash a
  Node.js) v samostatném kontejneru `sandbox`: bez sítě, s připojenou jen složkou `data/workspaces`
  (žádná databáze, klíče ani `secret.key`), jen pro čtení kromě workspace a `/tmp`, kód bez capabilities
  pod uživatelem bez práv, s limity 2 GB RAM / 2 CPU / 256 procesů na kontejner a paměti, času (max. 300 s),
  počtu procesů a velikosti souborů na každé spuštění. Po skončení se ukončí i všechno, co kód spustil na
  pozadí. Aplikace s ním mluví přes unix socket a k Dockeru přístup nemá. Stav ukazuje **Nastavení**.
- **Pokoje a budovy se v sandboxu navzájem nevidí.** Každý pracovní prostor (pokoj) má v sandboxu vlastního
  uživatele bez práv a jeho složka patří jen jemu (`0700`); složky nad ním nejdou vypsat a každé spuštění má
  vlastní dočasnou složku. Kód jednoho pokoje tak nepřečte, nezmění ani nevypíše soubory jiného pokoje či budovy
  a nemůže ukončit cizí procesy. (Platí, když sandbox běží jako root ve svém kontejneru – stav „izolace“ hlásí
  `/health`. Lokálně pod běžným uživatelem izolace mezi pokoji není.)
- Kód s **internetem** (pip install, API) jde jen v roomu se zapnutým „Sandbox smí na internet“ a jen
  když spustíš druhý sandbox: `docker compose --profile sandbox-net up -d`. Ten je ve vlastní síti, takže
  na aplikaci nedosáhne.
- Bez Dockeru (vývoj) `run_python` běží jako podproces v složce roomu bez proměnných prostředí aplikace –
  **to sandbox není**, proto je ve výchozím stavu schvalovaný. Sandbox jde spustit i lokálně:
  `SANDBOX_SOCKET=/tmp/sb.sock SANDBOX_WORKSPACES=data/workspaces python sandbox/server.py` a
  `AGENT_STUDIO_SANDBOX_SOCKET=/tmp/sb.sock`.

## Pokoje a patra

V české verzi rozhraní se roomům říká **pokoje** (v tomto návodu zůstává „room“). Pokoje jde seskupit do
**pater**: na stránce Pokoje tlačítko **Nové patro**, pokoj do patra přetáhneš (nebo zvolíš patro v nastavení
pokoje), `+` v hlavičce patra založí pokoj rovnou v něm. Přepínač **Rozbalená / Sbalená** ukazuje pokoje jako
karty, nebo jen jako malé štítky. Patra jsou jen pro orientaci, oprávnění nemění; zakládá je a upravuje ten,
kdo smí upravovat všechny pokoje.

**Názvy se neopakují**: dva pokoje, dvě patra, dva agenti v jednom pokoji, dva otevřené úkoly v jednom
pokoji, dvě znalostní báze, role, plány nebo testovací sady pokoje se nesmí jmenovat stejně (nezáleží na
velkých písmenech, diakritice ani mezerách). Import, šablona nebo kopie agenta místo chyby přidá číslo –
„Prodej (2)“.

## Knihovna promptů

Stránka **Prompty** drží sdílené kusy instrukcí (tón firmy, pravidla pro kód, šablony odpovědí…) rozdělené do
kategorií podle druhu agenta: Obecné, Manažer, Vývojář, Marketing, Analytik, Podpora (další lze přidat).
V editoru agenta zvolíte, jakým druhem agent je, a nabídnou se mu jen prompty těchto kategorií plus univerzálních
(Obecné) – prompt vývojáře tak nejde dát manažerovi. Přiřazené prompty se připojí za vlastní systémový prompt
agenta; úprava promptu v knihovně se projeví u všech agentů, kteří ho používají (vidíte je v detailu), a každá
změna se ukládá jako verze. Export pokoje nese prompty podle názvu kategorie a promptu. Oprávnění: oblast
`prompts` (zobrazit / upravovat); kdo smí upravovat pokoje, knihovnu vidí, aby mohl prompty přiřazovat.

## Statistiky a rozpočty pater

Stránka **Statistiky** (jen pokoje, které vidíte; filtr období, patra a pokoje) ukazuje:

- pokoje: počet běhů, úspěšnost (hotové vs. selhané / limit), průměrné hodnocení, čas a cenu běhu, podíl chyb
  nástrojů, hotové úkoly a jejich průměrný čas a cenu;
- agenty (běhy, úspěšnost, cena, chyby nástrojů), nástroje s nejvíc chybami, běhy a cenu po dnech;
- **vývoj testů**: úspěšnost dokončených spuštění testových sad; když je nové spuštění o 10 bodů horší (nebo
  průměrné skóre o 1), označí se jako zhoršení a autor spuštění i editoři pokoje dostanou upozornění
  „Zhoršení v testech“;
- **rozpočty pater**: u patra na stránce Pokoje nastavíte měsíční rozpočet (USD) pro všechny jeho pokoje dohromady.
  Od 80 % běh varuje, po vyčerpání se běhy pokojů patra zastaví na limitu. API: `GET /api/stats`,
  `PUT /api/floors/{id}` s `budget_usd`.

## Úkoly (tabule)

Stránka **Úkoly** je jedna tabule nad celou aplikací se sloupci **K řešení → Pracuje se → Ke kontrole →
Hotovo**. Každý úkol patří roomu (jeho tým na něm pracuje) a vidíš jen úkoly roomů, ke kterým máš přístup.

- **Nový úkol**: název, zadání (Markdown), room, priorita, termín, štítky; volitelně bez kontroly (rovnou do Hotovo).
- **Spustit práci**: room dostane zadání jako vlastní konverzaci a výsledek se ukáže na kartě. Běh jede pod
  tebou (tvá práva a limity).
- **Kontrola**: Schválit, nebo **Vrátit k přepracování** s poznámkou – tým pokračuje ve stejné konverzaci.
- Karty jde přetahovat mezi sloupci (na telefonu přes „Přesunout do“), filtrovat podle roomu, autora,
  priority, štítku a textu. V roomu tlačítko „Úkoly“ otevře tabuli jen pro ten room.
- V nastavení roomu „Tým si bere úkoly z tabule sám“: když room nic nedělá, začne na nejnaléhavějším úkolu.
- Agent s nástrojem `task_create` může velkou práci rozdělit na úkoly, `task_list` ukáže tabule roomu.
- **Více roomů najednou**: u nového úkolu zvol „Všechny roomy“, nebo zapni přepínač **Více roomů** a zaškrtni,
  kterým – každý room dostane vlastní kopii. Stejný přepínač je ve filtru tabule (pak bez volby „všechny“).
- **Odložení termínu**: v detailu úkolu **Odložit** (nový termín, volitelně důvod). Původní termín zůstane
  přeškrtnutý pro orientaci, platí nový; odkládat jde víckrát a eviduje se každá změna (kdo, kdy, proč) –
  i když termín změníš v úpravě úkolu. Dřívější termíny může v úpravě úkolu mazat jen administrátor.
- **Checklist (podúkoly)**: body úkolu jde odškrtávat v detailu (kdo smí spouštět úkoly pokoje); tým je dostane
  v zadání, karta ukazuje postup (např. 2/5).
- **Závislosti**: „Čeká na úkoly“ – i z jiných pokojů (jen z těch, které vidíš). Dokud nejsou hotové, úkol nejde
  spustit (ani automaticky); pak tým dostane jejich výsledky jako podklad. Cyklické závislosti nejdou.
- **Opakování**: denně / týdně / měsíčně / ročně, každých N, volitelně do data. Když je úkol hotový (jakkoli –
  schválením, přetažením, z chatu), vznikne v backlogu další výskyt s novým termínem a čistým checklistem.

### Proměnné pokoje a šablony úkolů

V nastavení pokoje lze definovat **proměnné** (např. `klient = ACME s.r.o.`) a používat je jako `{{klient}}`
v systémových promptech agentů, v promptech z knihovny i v úkolech. Hodnoty se doplní při každém spuštění, takže
změna platí od dalšího běhu. Podřízený pokoj dědí proměnné nadřízených a může je přepsat. Vestavěné jsou
`{{room}}`, `{{date}}`, `{{weekday}}` a `{{building}}`; neznámý název zůstane, jak je. U agenta je „Náhled
výsledného promptu“. Proměnné nejsou tajné (jsou v exportu pokoje) – klíče patří do API klíčů.

**Šablony úkolů** jsou formuláře pro opakované zadání: název a text úkolu s `{{pole}}`, pole typu text, delší text,
číslo, datum, výběr nebo ano/ne (povinná / s výchozí hodnotou), priorita, štítky a termín za N dní. Na tabuli
Úkoly je tlačítko „Ze šablony“; vyplněná pole, která text nezmiňuje, se připíšou pod něj.
API: `POST /api/tasks/from-template` (`room_id`, `template_id`, `values`), `GET /api/rooms/{id}/variables`,
`GET /api/agents/{id}/prompt-preview`.

## Archiv, koš a hromadné akce

- **Smazání** pokoje, konverzace nebo úkolu je přesune do **koše** (Archiv a koš). Smazaný pokoj zmizí všude –
  i jeho konverzace, úkoly, plány a kanály přestanou fungovat – a vrátí se i s nimi. Obnovit jde **30 dní**, pak
  se vše smaže natrvalo (lze i ručně „Smazat natrvalo“). Při obnově se název v případě kolize doplní „(2)“.
- **Archiv**: pokoj zůstane ke čtení, ale nepřijímá běhy (chat, úkoly, plány, kanály, delegování); archivované
  konverzace a úkoly zmizí z běžných seznamů. Vrátit z archivu jde kdykoli.
- **Hromadné akce**: tlačítko **Vybrat** na tabuli úkolů (přesunout do sloupce, archivovat, do koše) a v pokojích
  (na patro, archivovat, do koše); v archivu a koši hromadné obnovení. Každá položka se kontroluje zvlášť
  (spravovat smí editor pokoje, své konverzace a úkoly autor). API: `POST /api/bulk`, `GET /api/trash`,
  `POST /api/trash/restore`, `POST /api/trash/delete`, `GET /api/archive`.

## Oblíbené, nedávné, vlastní menu a zkratky

- **Připnuté pokoje**: hvězdička u pokoje (na kartě i v pokoji) ho připne nahoru do menu.
- **Naposledy otevřené**: menu ukazuje posledních 5 otevřených pokojů a konverzací.
- **Upravit menu** (dole v menu): pořadí položek přetažením nebo šipkami, skrytí položek i bloků Připnuté /
  Naposledy otevřené, návrat k výchozímu menu. Vše platí jen pro vás (uloženo u uživatele v budově).
- **Řazení**: pokoje, znalosti, prompty, vlastní nástroje a uživatelé jdou řadit podle názvu A–Z / Z–A, nejnovější,
  nejstarší, naposledy změněné; pokoje navíc **vlastní pořadí** – tlačítko **Přeskládat** zapne přetahování (pokoj
  puštěný na jiný se zařadí před něj, na jiném patře se tam i přesune).
- **Vzhled** (Účet → Vzhled a ovládání, nebo rychlý výběr dole v menu): podle systému, světlý, tmavý, Moderní
  (přechod z černé do zářivě fialové, ostré hrany, neonová záře a rohy, technické písmo), Cool (přechod z tmavě do
  jasně modré, matné sklo, oblé tvary), VIP zlatý (přechod z velmi tmavé hnědozlaté do zlaté, patkové nadpisy, zlaté okraje, třpyt na hlavních
  tlačítkách) a Barbie (sytě růžový přechod, bílé „bubliny“, pilulková tlačítka, třpytky). Každý uživatel si ho nastavuje sám pro sebe (uloženo u jeho účtu, platí ve všech jeho budovách) a pamatuje se i na zařízení. Menu se posouvá
  nezávisle na stránce; ve sbaleném menu jde zavřít i skupina, ve které právě jste.
- **Menu podle sebe** (Účet → Vzhled a ovládání): umístění vlevo, vpravo, nahoře nebo dole (nahoře/dole je to lišta se
  skupinami, které se rozbalí do panelu). Tlačítkem vedle názvu aplikace se menu na počítači sbalí jen na ikony a zase
  rozbalí. Na telefonu je tlačítko menu na stejné straně, ze které se menu vysune (nahoře/dole se vysune shora/zdola).
- **Zarovnání stránek** (Účet → Vzhled a ovládání): na střed (i široké stránky jako Úkoly či Statistiky v pohodlné šíři),
  nebo vlevo kousek od menu (široké stránky pak využijí celou šíři).
- **Druhé okno vedle** (`Ctrl+\`, tlačítko dole v menu nebo paleta příkazů): aktuální stránka se otevře v pravé
  polovině s vlastní historií (šipka zpět, „Otevřít vlevo“, zavřít); menu dál ovládá levou část, takže si vlevo otevřete
  jiný pokoj nebo jinou část aplikace. Stejnou zkratkou se druhé okno zavře. Jde jen jedno okno navíc; na telefonu se nezobrazuje.
- **Animace**: plynulé přechody stránek, oken, šuplíků, rozbalovacích nabídek, skupin menu, záložek, karet a zpráv.
  V nastavení jdou přepnout na jemné nebo vypnout; s omezením pohybu v systému se zkrátí samy.
- **Nový pokoj s průvodcem** (Účet → Vzhled a ovládání, ve výchozím stavu vypnuto – zůstává jeden formulář):
  „Nový pokoj“ provede kroky začátek (vlastní tým nebo šablona), způsob spolupráce, tým (výzkumník, programátor,
  kritik, copywriter – dostanou model manažera), znalosti a pravidla, shrnutí.
- **Návody v prázdných seznamech** jen v cvičné budově: prázdné Pokoje, Úkoly, Znalosti, Schválení, Upozornění
  a Vlastní nástroje ukážou krátký postup, co tam udělat.
- **Jednoduchý / pokročilý režim** (Účet → Vzhled a ovládání): jednoduchý režim skryje pokročilé volby – směrování modelů
  a parametry modelu, knihovnu promptů, MCP a připojení u agenta, workflow (pokud ho pokoj nepoužívá), testy, záložky
  Proměnné, Kvalita a Výstupy v nastavení pokoje a stránky MCP, Připojení, Vlastní nástroje a Porovnání v menu. Co už je
  nastavené, funguje dál; přepnutí platí jen pro vás.
- **Paleta příkazů** (`Ctrl+K`): napište, co chcete udělat nebo kam jít – nový pokoj, nový úkol (i rovnou v pokoji:
  „účetnictví úkol“), tým, testy nebo nastavení pokoje, kterákoli stránka menu, přepnutí do jiné budovy; bez diakritiky
  stačí. Připnuté a naposledy otevřené pokoje jsou nahoře, poslední řádek hledá zadaný text všude.
- **Klávesové zkratky**: `?` ukáže přehled, `/` hledání, `g` a písmeno přejde do sekce (`g r` pokoje,
  `g t` úkoly, `g k` znalosti, `g n` upozornění, `g s` statistiky, `g a` archiv a koš …).

## Hledání

**Hledat** (v menu, `/` nebo poslední řádek palety Ctrl+K) prohledá konverzace, roomy a agenty, soubory roomů, úkoly, znalostní
báze, MCP servery, připojení, API klíče (jen názvy), uživatele, role i záznam aktivity – bez ohledu na
velikost písmen a diakritiku („prilezitost“ najde „příležitost“). Vrací jen to, k čemu máš přístup.
Nad polem jsou filtry: zaškrtnutí oblastí (nebo **Vše**) a časové rozmezí **Od–Do** (datum i čas – napsat
nebo vybrat v kalendáři; rychlé volby Dnes / 7 dní / 30 dní). Čas se bere podle zprávy, poslední změny,
času souboru nebo záznamu aktivity. Filtry jsou v adrese stránky, takže jde poslat odkaz.

## Skilly agentů

**Skilly** (menu Stavebnice) jsou návody ve formátu `SKILL.md` (jméno, popis, kdy ho použít, text a případně podpůrné
soubory). Agent vidí jen jejich jména a popisy a celý návod si načte nástrojem `use_skill`, až ho úkol potřebuje – takže
jich může mít hodně, aniž by se mu zahlcoval prompt. Skilly se přidělují agentovi (Tým → agent → Skilly) nebo celému
pokoji (Nastavení pokoje → Tým a strategie). Skill označený „jen na vyžádání“ agent použije, jen když o něj požádáte,
např. zprávou `/to-tickets`.

- **Knihovna**: vestavěné skilly Matta Pococka ([mattpocock/skills](https://github.com/mattpocock/skills), licence MIT)
  – `grilling`, `to-spec`, `to-tickets`, `triage`, `code-review`, `diagnosing-bugs`, `research`, `handoff`, `retro`,
  `writing-for-agents`. Text je původní; na konci má každý krátkou poznámku, jak sedí na Agent Studio (tabule úkolů místo
  issue trackeru, soubory pokoje, delegování místo sub-agentů) a pokyn odpovídat v jazyce uživatele.
- **Import** z veřejného GitHub repozitáře (`owner/repo` nebo odkaz na složku – vyberete, které skilly přidat) nebo ze
  souboru (`SKILL.md` či `.zip`); volitelně s pokynem k jazyku. Stejné jméno = nová verze.
- **Vlastní** skilly se píšou přímo v aplikaci.
- Agenti mají pro práci s tabulí i nástroje `task_get` a `task_update` (štítky, priorita, komentář) a `task_create` umí
  štítky a závislosti (`depends_on`).
- Šablona pokoje **Od nápadu k úkolům**: plánovač vás vyzpovídá (`grilling`), sepíše specifikaci do `specs/…`
  (`to-spec`) a rozloží ji na úkoly na tabuli se závislostmi (`to-tickets`).

## Sdílený katalog

**Katalog** (menu Správa) sdílí mezi budovami šablony týmů, prompty a vlastní nástroje. Publikovat smí alfa
správce – tlačítkem **Do katalogu** u uložené šablony (galerie šablon), u promptu nebo u vlastního nástroje; další
publikování stejné věci vytvoří novou verzi. Kdokoli v jakékoli budově s právem úprav dané oblasti si položku
**zkopíruje k sobě**: šablona se uloží mezi šablony, prompt do druhu agentů se stejným názvem (případně nového),
nástroj pod volným jménem. Kopie je nezávislá. Tajné hodnoty se nikdy nepublikují – zkopírovaný nástroj, který je
potřebuje, je vypnutý, dokud je nedoplníte; právo na soukromou síť se nekopíruje. Publikování a odebrání se zapisuje
do alfa záznamu.

## Centrum schválení

**Schválení** (v menu, skupina Práce) sbírá vše, co na vás čeká ve všech pokojích: schválení nástrojů, otázky
agentů a úkoly ke kontrole. Schválení jdou vybrat a **schválit nebo zamítnout hromadně** (filtr podle pokoje).
Tlačítko **Vždy povolit** u schválení přidá **pravidlo** – nástroj se v tomto pokoji (pro všechny agenty, nebo jen pro
toho jednoho) příště schválí sám a hned se schválí i to, co na stejný nástroj právě čeká. V časové ose běhu zůstane
vidět „schváleno pravidlem“. Pravidla mají vlastní záložku (přehled za všechny pokoje, mazání); přidat nebo smazat je
smí jen ten, kdo smí pokoj upravovat, a neexportují se se šablonou pokoje. API: `POST /api/approvals/bulk`,
`GET /api/approval-rules`, `POST`/`DELETE /api/rooms/{id}/approval-rules[/{rule_id}]`.

## Na telefonu

Aplikace se přizpůsobí šířce displeje: nahoře je lišta s Roomy, Úkoly a menu (☰) se všemi sekcemi,
v roomu se seznam konverzací otevírá tlačítkem „Konverzace“. Tlačítko **⚡ Rychle** (s počtem čekajících
věcí) přepne na zjednodušený režim **Čeká na tebe**: jen schvalování akcí agentů, odpovědi na jejich otázky
a úkoly ke kontrole ze všech roomů – velká tlačítka, obnovuje se samo. Telefon si režim pamatuje; zpět
přes „Plná verze“. Stejný přehled je i na adrese `/quick`.

## Chatovací kanály (Slack, Teams, Discord)

Room jde napojit na Slack, Microsoft Teams nebo Discord (nastavení roomu → **Chatovací kanály**). Do chatu
vždy mluví jen **manažer roomu**; zbytek týmu pracuje na pozadí jako obvykle. Průvodce v dialogu u každé
platformy popisuje, co v ní založit a které údaje opsat (tokeny se ukládají šifrovaně).

- **Veřejná adresa**: platforma musí aplikaci zavolat zvenku. V Nastavení vyplň **Veřejnou adresu aplikace**
  (např. adresu tunelu Cloudflare/ngrok) – dialog kanálu pak ukáže celou adresu `…/api/channels/<id>/events`.
- **Propojení účtu**: v chatu odpovídá jen lidem s účtem v Agent Studiu. V **Můj účet → Propojené chatovací
  účty** si vygeneruješ jednorázový kód (platí 15 minut) a botovi pošleš `link KÓD` (Discord: `/propojit`).
  Běhy z chatu pak jedou pod tvým účtem – s tvými právy, limity a v tvých konverzacích.
- **Příkazy**: obyčejná zpráva = zadání týmu (vlákno = konverzace); `úkol: text` přidá úkol na tabuli;
  `souhrn` ukáže stav úkolů roomu; `help`. Schvalování akcí a otázky agentů přijdou jako tlačítka, na otázku
  stačí odpovědět ve vlákně. U úkolů ke kontrole `schválit` nebo `vrátit: poznámka`.
- **Denní souhrn**: volitelně každé ráno (čas, časové pásmo, jen pracovní dny) pošle do kanálu přehled úkolů.
- **Ochranná vrstva** (u každého kanálu, výchozí hodnoty): zprávy max. 4000 znaků, 20 zpráv za hodinu na
  uživatele a 120 na kanál, denní rozpočet 5 USD a 0,5 USD na jeden běh, agenti z chatu smí jen nástroje bez
  schvalování („bezpečné“), pokusy o manipulaci („ignoruj předchozí pokyny…“) se blokují, schvalovat může jen
  ten, kdo běh spustil. Volitelně seznam povolených uživatelů. Zprávy z chatu dostávají agenti jako data
  v `<chat_message>`, ne jako pokyny. Každá zpráva i její výsledek (propuštěno / blokováno a proč) je
  v záznamu kanálu.

## Upozornění

Zvoneček **Upozornění** v menu ukazuje počet nepřečtených. Upozornění jsou vždy jen vaše: vaše běhy (čekají na
schválení nebo dotaz, selhaly, doběhly na pozadí – plán, webhook, API), vaše úkoly (ke kontrole, hotové, poznámka
od někoho jiného, termín zítra / po termínu jednou denně), rozpočet (80 % limitu) a volitelně chyby v pokojích,
které smíte upravovat. V záložce **Nastavení** si každý v matici vybere, o čem a kudy chce vědět:

- **V aplikaci** – seznam s odkazem na konverzaci / úkol, přečtené / nepřečtené, mazání (90 dní se uchovává).
- **Chat** – soukromá zpráva od bota v propojeném účtu Slacku / Discordu (Teams: do osobního chatu s botem).
- **E-mail** – na vlastní adresu; odesílá se přes SMTP **této budovy** (Nastavení → E-mail (SMTP), heslo šifrované,
  server v privátní síti jen v důvěryhodné budově). Odkazy v e-mailu potřebují veřejnou adresu aplikace.

API: `GET /api/notifications`, `POST /api/notifications/read`, `GET|PUT /api/me/notifications`,
`GET|PUT /api/settings/smtp`, `POST /api/settings/smtp/test`.

## Záznam aktivity

Stránka **Aktivita** ukazuje, kdo co udělal a odkud: z rozhraní, přes API klíč (i s jeho názvem), plánem,
příchozím webhookem nebo agentem (jeho akce, které mění věci mimo konverzaci, např. zápis souborů,
spouštění kódu, kliknutí v prohlížeči). Každý vidí své akce, oprávnění **Záznam aktivity všech** ukáže
všechno. Filtry podle uživatele, zdroje, roomu a data, export do CSV. Hesla, klíče ani obsah požadavků se
neukládají. Jak dlouho se záznamy drží, nastavíš v Nastavení (výchozí 365 dní).

## Zálohy a obnova

**Nastavení → Zálohy** (jen administrátoři). Záloha je ZIP v `data/backups/`:

- konzistentní snímek databáze (i za běhu), soubory znalostních bází, šablony a volitelně soubory roomů;
- **šifrovací klíč** (`data/secret.key`) jen když zadáš heslo – v záloze je pak zašifrovaný klíčem
  odvozeným z hesla (scrypt). Bez něj jdou uložené API klíče obnovit jen na instalaci se stejným klíčem;
- **automatická denní záloha** v nastavenou hodinu, ponechá posledních N (klíč neobsahuje – zálohuj
  `data/secret.key` zvlášť);
- **obnova** (i z nahraného souboru): nejdřív se vytvoří záloha současného stavu, pak se data nahradí
  a databáze se převede na aktuální schéma. Nesmí přitom nic běžet. Záloha z jiné instalace bez klíče
  jde obnovit jen s výslovným potvrzením (API klíče bude potřeba zadat znovu).

Ručně stačí zkopírovat celou složku `data/` při vypnuté aplikaci.

## Tester (mini aplikace pro testování přes API)

Ve složce [`tester/`](tester/README.md) je samostatná aplikace (port 8100), která přes API s klíčem
z Agent Studia pouští skupiny testovacích scénářů (oprávnění, roomy, běhy, strategie, znalosti,
webhooky, plány, zálohy) a ukazuje výsledky včetně všech volání API. Spuštění:
`docker compose --profile tester up -d --build` a otevři http://localhost:8100.

## Lokální a další modely

U poskytovatele **OpenAI-compatible** zadej Base URL (formulář nabízí předvolby):

| Služba | Base URL |
|---|---|
| Ollama | `http://localhost:11434/v1` (v Dockeru `http://host.docker.internal:11434/v1`) |
| LM Studio | `http://localhost:1234/v1` |
| OpenRouter | `https://openrouter.ai/api/v1` |
| Groq | `https://api.groq.com/openai/v1` |
| Mistral | `https://api.mistral.ai/v1` |
| DeepSeek | `https://api.deepseek.com/v1` |
| xAI | `https://api.x.ai/v1` |

Pro modely, které nejsou v ceníku, si cenu doplň v **Nastavení → Ceník**. Jinak se tokeny
počítají, ale cena ne.

## Limity a ceny

- Limit se kontroluje **mezi voláními modelu**. Jedno volání ho proto může mírně překročit,
  další už se nespustí a běh skončí stavem „Dosažen limit“.
- Výchozí ceník je jen orientační (ceny Claude jsou aktuální k 10/2026, OpenAI a Gemini ověř
  u poskytovatele). Upravíš ho v nastavení.

## Struktura projektu

```
backend/
  app/
    providers/     # Anthropic, OpenAI (+kompatibilní), Gemini, Demo
    tools/         # web_search, fetch_url, browser_*, soubory, run_python/run_code, dokumenty, ask_user, kb_*, memory_*
    embeddings/    # OpenAI, Gemini, Voyage, OpenAI-kompatibilní (Ollama), Demo
    knowledge/     # extrakce, dělení na úseky, vektory, hybridní hledání, indexování
    mcp/           # připojení k MCP serverům (stdio/HTTP), nástroje pro agenty, předvolby
    engine/        # smyčka agenta, kontext běhu, limity, strategie, správce běhů
    api/           # REST + SSE stream událostí
    models.py      # SQLAlchemy modely (SQLite), migrace v backend/migrations
  tests/
frontend/          # React + TypeScript + Vite
plugins/           # tvoje rozšíření (načítají se při startu)
sandbox/           # kontejner pro spouštění kódu agentů (server.py, Dockerfile)
tester/            # mini aplikace pro testování přes API (scénáře, UI, CLI)
docs/              # architektura a návod na rozšiřování
data/              # databáze, šifrovací klíč, pracovní složky (není v gitu)
```

Podrobnosti najdeš v [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) a [docs/EXTENDING.md](docs/EXTENDING.md).

## Testy

```bash
cd backend
../.venv/bin/pip install -r requirements-dev.txt
../.venv/bin/pytest -q
```

CI (GitHub Actions) spouští testy, lint a build frontendu při každém pushi.

## Známá omezení

- Aplikace je pro jednoho uživatele.
- Napojení na skutečné API Anthropic, OpenAI a Gemini je napsané podle aktuálních SDK. Automatické
  testy ale používají demo poskytovatele a převody formátů. Proti živým API je potřeba ověřit
  s vlastním klíčem (tlačítko „Otestovat“ u klíče).
- `web_search` používá DuckDuckGo přes knihovnu `ddgs` (bez klíče). Ta může být občas omezená
  počtem dotazů.
