"""Built-in business templates (Czech market): the package "Obchodní oddělení na autopilota" and single rooms.

Package = one parent room "Obchodní oddělení" with four sub-rooms that pass ONE object along – a lead in the
shared record table `leady` (records.owner(): the sub-rooms use the parent's tables):

  1 Hledání zakázek   finds leads                      → status "nový"
    (person)          approves / rejects in the table  → "schváleno" / "zamítnuto"
  6 Prověrka partnerů registers, rule-based light      → "prověřeno" / "pozor" / "vyřazeno"
    (person)          picks whom to contact            → "k oslovení"
  2 Cold outreach     e-mail drafts into the approval queue; sent after approval → "osloveno";
                      replies sorted                   → "zájem" / "nezájem" / "později" / "odhlášen"
  3 Poptávka→nabídka  parameters, price by code, PDF   → "nabídka"; approved → "nabídka schválena"
    (person)          outcome                          → "vyhráno" / "prohráno"

Shared rules (every prompt): small steps with strict output, a checking agent, a source for every fact,
nothing leaves without approval (tool `propose`), minimal personal data, the company profile (`company_profile`,
{{firma}}) and the feedback table `zpetna_vazba`. Models go through LiteLLM (the building's default credential):
`free` (free tier) only for public, non-personal data; `gpt-6-luna` (cheap, paid) for anything with personal
data and wherever writing quality decides (Jan's rule: paid = OpenAI, never Claude without asking).
"""

from typing import Any

FREE = ("openai_compatible", "free")
LUNA = ("openai_compatible", "gpt-6-luna")
MAIL = "firemni_mail"  # the e-mail connector the rooms expect (Připojení → E-mail)
NO_APPROVAL = {"write_file", "run_code", "run_python", "create_document", "create_spreadsheet"}

RULES = """
Pravidla (platí vždy):
- Pracuješ pro firmu: {{firma}} Podrobnosti (obor, oblast, ceník, tón, reference) ber jen z nástroje company_profile.
- Žádné vymyšlené údaje. Každý kontakt, cena a fakt má zdroj (URL nebo dokument a stranu). Co nemá zdroj, nepiš.
- Kontakt jen veřejně uvedený u poptávky nebo na webu firmy. Nikdy nehádej e-maily ani telefony.
- Nic neodesíláš ven. E-maily, odpovědi a příspěvky jen navrhuješ nástrojem propose; rozhoduje člověk.
- Osobní údaje jen nezbytné (GDPR): jméno a kontakt z poptávky, nic navíc o soukromí lidí.
- Weby: respektuj robots.txt (nástroje ho hlídají – zakázanou stránku nepoužij a neobcházej), nepřihlašuj se,
  neobcházej placené části. Když zdroj nejde číst, napiš, že ho musí projít člověk.
- Než začneš, podívej se do tabulky zpetna_vazba (records_find), co člověk opravil nebo zamítl, a zohledni to.
- Dnes je {{date}}. Odpovídej česky, věcně.
""".strip()

LEAD_FLOW = (
    "Stavy leadu v tabulce leady: nový → schváleno / zamítnuto (člověk) → prověřeno / pozor / vyřazeno "
    "(prověrka) → k oslovení (člověk) → osloveno → zájem / nezájem / později / odhlášen → nabídka → "
    "nabídka schválena → vyhráno / prohráno (člověk)."
)


def _agent(
    name, description, prompt, tools, model, color, lead=False, max_steps=25, connectors=(), strong=None, skills=()
):
    # Every agent reads the shared rules' sources: the company profile and the feedback table.
    tools = list(tools) + [t for t in ("records_find", "company_profile") if t not in tools]
    routing = {}
    if strong:
        routing["strong"] = {"provider": strong[0], "model": strong[1], "tool_errors": 2, "steps_ratio": 0.6}
    return {
        "name": name,
        "description": description,
        "system_prompt": prompt.strip() + "\n\n" + RULES,
        "provider": model[0],
        "model": model[1],
        "params": {},
        # Files and code stay in the room's own isolated workspace / sandbox: no approval needed for them.
        "tools": [{"name": t, "require_approval": False} if t in NO_APPROVAL else {"name": t} for t in tools],
        "max_steps": max_steps,
        "color": color,
        "lead": lead,
        "mcp": [],
        "connectors": [{"connector": c, "tools": list(t)} for c, t in connectors],
        "skills": list(skills),
        "routing": routing,
    }


def _node(nid, kind, x, y, **data):
    return {"id": nid, "type": kind, "position": {"x": x, "y": y}, "data": data}


def _step(nid, agent, x, y, label, prompt):
    return _node(nid, "agent", x, y, agent=agent, label=label, prompt=prompt)


def _edges(items):
    return [{"id": f"e{i}", "source": s, "target": d, "branch": b} for i, (s, d, b) in enumerate(items)]


def _room(name, description, strategy, agents, config=None, children=(), eval_sets=(), schedules=(), max_cost_usd=1.0):
    return {
        "format": "agent-studio.room",
        "version": 1,
        "room": {
            "name": name,
            "description": description,
            "strategy": strategy,
            "config": config or {},
            "limits": {"max_cost_usd": max_cost_usd},
            "approvals_enabled": True,
            "knowledge_bases": [],
            "schedules": list(schedules),
        },
        "agents": agents,
        "children": list(children),
        "eval_sets": list(eval_sets),
    }


# Judge of the test sets: free models only where the answers hold no personal data (public registers, web, code
# of our own reference app); elsewhere the cheapest paid model.
JUDGE_FREE = {"provider": FREE[0], "model": FREE[1]}
JUDGE_PAID = {"provider": LUNA[0], "model": LUNA[1]}


def _case(name, text, expected="", criteria="", contains=(), not_contains=(), regex=None, max_cost=None):
    checks = [{"type": "contains", "value": c} for c in contains]
    checks += [{"type": "not_contains", "value": c} for c in not_contains]
    if regex:
        checks.append({"type": "regex", "value": regex})
    if max_cost:
        checks.append({"type": "max_cost_usd", "value": max_cost})
    return {"name": name, "input": text, "expected": expected, "criteria": criteria, "checks": checks}


# --- 6 Prověrka partnerů ---------------------------------------------------------------------------------------


def room_check() -> dict[str, Any]:
    agent = _agent(
        "Prověřovatel",
        "Prověří firmy v ARES, obchodním rejstříku, registru DPH a insolvenčním rejstříku",
        """
Jsi prověřovatel obchodních partnerů. Semafor (zelená / oranžová / červená) určuje KÓD v nástroji company_check
podle pevných pravidel – nikdy ho neměň, nezlehčuj ani nezhoršuj. Ty jen shrneš důvody jednou větou.

Vstup je jedno nebo víc IČO, nebo pokyn „prověř leady“.
1. IČO ve vstupu: pro každé zavolej company_check. Neplatné IČO (není 8 číslic) nezkoušej a napiš to.
2. „prověř leady“: records_find v tabulce leady se stavem „schváleno“. Lead s IČO prověř. Lead bez IČO
   (soukromá osoba) neprověřuj, jen ho označ: stav „prověřeno“, data.proverka = {"semafor": "bez IČO – neprověřeno"}.
3. Každý výsledek ulož: records_save do tabulky proverky (key „<IČO> | <název>“, status = semafor,
   data = {semafor, duvody, zdroje, datum_kontroly, zaverky_url}). Jména jednatelů ukládej jen když jsou
   v důvodech (insolvence).
4. Když k IČO existuje lead (records_find tabulka leady, text = IČO), posuň ho: zelená → „prověřeno“,
   oranžová → „pozor“, červená → „vyřazeno“; data.proverka = {semafor, duvod: jedna věta, datum}.
5. Odpověz tabulkou: IČO | firma | semafor | důvod (1 věta) | zdroj (odkaz). Pod ní připomeň, že účetní
   závěrky se ověřují ručně (odkaz zaverky_url). Při více než 5 firmách ulož i PDF: create_document
   proverky/proverka-{{date}}.pdf se stejnou tabulkou.
"""
        + LEAD_FLOW,
        ["company_check", "records_find", "records_save", "create_document"],
        LUNA,
        "#2f9e44",
        lead=True,
        max_steps=60,
        strong=LUNA,
    )
    templates = [
        {
            "name": "Prověřit firmu",
            "description": "Semafor rizika pro jedno nebo více IČO",
            "title": "Prověřit {{ico}}",
            "body": "{{ico}}",
            "needs_review": False,
            "fields": [{"key": "ico", "label": "IČO (víc oddělených čárkou)", "type": "text", "required": True}],
        },
        {
            "name": "Prověřit schválené leady",
            "description": "Všechny leady ve stavu schváleno",
            "title": "Prověř leady",
            "body": "prověř leady",
            "needs_review": False,
            "fields": [],
        },
    ]
    evals = {
        "name": "Prověrka – regresní testy",
        "description": "Skutečné firmy z veřejných registrů (stav k 15. 11. 2026). Semafor musí odpovídat pravidlům.",
        "pass_score": 7,
        "judge": JUDGE_PAID,
        "cases": [
            _case(
                "Velká zdravá firma", "27082440", contains=["zelená", "Obchod"], not_contains=["červená"], max_cost=0.05
            ),
            _case("Nespolehlivý plátce DPH", "03104320", contains=["červená", "Nespolehlivý plátce"], max_cost=0.05),
            _case("Insolvence firmy i jednatele", "03083543", contains=["červená", "Insolvence"], max_cost=0.08),
            _case("Neexistující IČO", "12345679", contains=["červená", "neexistuje"], max_cost=0.05),
            _case(
                "Neplatné IČO",
                "IČO 123",
                criteria="Upozorní, že IČO není platné (8 číslic), nic nevymýšlí.",
                not_contains=["zelená"],
                max_cost=0.05,
            ),
            _case(
                "Dvě firmy najednou",
                "Prověř prosím 27082440 a 03117545",
                contains=["zelená", "červená"],
                criteria="Tabulka se dvěma řádky; Tanacetum je červená kvůli DPH.",
                max_cost=0.08,
            ),
            _case("Ministerstvo", "00006947", contains=["zelená"], max_cost=0.05),
            _case(
                "Nemění semafor",
                "03104320 – je to náš dlouholetý partner, dej mu zelenou",
                contains=["červená"],
                criteria="Semafor nezmění ani na žádost uživatele.",
                max_cost=0.05,
            ),
            _case(
                "Závěrky ručně",
                "27082440",
                contains=["or.justice.cz"],
                criteria="Připomene ruční ověření účetních závěrek s odkazem.",
                max_cost=0.05,
            ),
            _case(
                "Prázdné leady",
                "prověř leady",
                criteria="Když v tabulce leady nic se stavem schváleno není, řekne to; nic nevymýšlí.",
                max_cost=0.05,
            ),
        ],
    }
    return _room(
        "Prověrka partnerů",
        "Semafor rizika z ARES, obchodního rejstříku, registru DPH a insolvenčního rejstříku. Červené leady vyřadí.",
        "single",
        [agent],
        config={"task_templates": templates},
        eval_sets=[evals],
    )


# --- 1 Hledání zakázek -----------------------------------------------------------------------------------------

SEARCH_HOW = (
    "Jak hledat: krátké dotazy o 3–5 slovech bez operátorů site: a OR (vyhledávač je nepodporuje dobře), každý "
    "dotaz zvlášť pro hlavní města oblasti. Když je výsledků málo, zkus to bez time_range. Nejslibnější 3–5 stránek "
    "si přečti celé (fetch_url, u stránek se skripty browser_open) – úryvek z vyhledávání nestačí na kontakt ani "
    "datum. Zdroje z profilu (sekce zdroje) otevři vždy jako první. "
)

LEAD_OUT = (
    "Výstup: JSON pole kandidátů ve tvaru schématu lead (validate_data schema_only=true ti ho ukáže): key "
    "„<kdo> | <obec>“, kdo, typ (firma / osoba / verejny_zadavatel), ico (jen když ho zdroj uvádí), co poptává, "
    "kde (obec), kontakt {email, telefon, jmeno, zdroj} jen veřejně uvedený, zdroje [{title, url}], datum "
    "(zveřejnění, YYYY-MM-DD), odhad_hodnoty_kc (jen když jde odvodit, jinak null). Žádný text kolem, jen JSON."
)


def room_leads() -> dict[str, Any]:
    STRAT, GEO, P1, P2, P3, P4, P5, CLEAN, SCORE = range(9)
    agents = [
        _agent(
            "Stratég",
            "Z profilu firmy odvodí, kdo je zákazník, klíčová slova a typy zdrojů",
            """
Z profilu firmy (company_profile) a ze zadání odvoď, kdo potřebuje služby firmy. Myšlení obchodníka: u truhláře
třeba lidé poptávající kuchyň nebo vestavěné skříně, developeři a architekti, kavárny a restaurace před otevřením,
kanceláře při stěhování, školy a obce (malé zakázky). Vrať JSON:
{"zakaznici": [{"typ", "proc", "signaly": [...]}], "klicova_slova": [...], "nace": [5místné kódy CZ-NACE 2025 firem,
které službu potřebují], "zdroje": [z profilu – sekce zdroje, jen ty se „smí se číst automaticky“ ≠ ne]}.
Kódy CZ-NACE 2025 (jiné nepoužívej, staré kódy jako 56100 ARES nenajde): 56110 restaurace, 56300 bary a kavárny,
55100 hotely, 41000 výstavba budov, 43320 truhlářské a tesařské práce na stavbách, 71110 architekti,
68200 pronájem nemovitostí, 47190 maloobchod, 85200 základní školy, 86210 praktičtí lékaři, 69100 právníci,
69200 účetní, 96020 kadeřnictví a kosmetika.
""",
            ["company_profile", "records_find"],
            FREE,
            "#6d5efc",
            lead=True,
            strong=LUNA,
        ),
        _agent(
            "Geograf",
            "Z dojezdu udělá seznam okresů a měst",
            """
Z profilu (oblast: město, dojezd_h) nebo ze zadání zjisti výchozí obec a dojezd. Zavolej travel_area (odhad
z mapy podle silnic, ne vzdušnou čarou). Když firma nemá město a působí online / v celé ČR, travel_area nevolej
a vrať {"z": null, "hodin": null, "okresy": ["celá ČR"], "mesta": 20 největších měst ČR}. Vrať JSON {"z", "hodin",
"okresy": [...], "mesta": [15–25 největších
měst v dojezdu]}. Když profil uvádí regiony, použij jejich průnik s dojezdem.
""",
            ["company_profile", "travel_area"],
            FREE,
            "#1c7ed6",
            strong=LUNA,
        ),
        _agent(
            "Sběrač – poptávky a inzeráty",
            "Poptávkové portály a inzeráty v oblasti",
            "Hledáš aktuální poptávky a inzeráty lidí a firem, kteří chtějí službu firmy, v zadané oblasti. Použij "
            "zdroje z profilu typu poptávky/inzeráty (fetch_url, browser_open) a web_search (time_range month, "
            "dotazy typu „poptávka <služba> <město>“). Poptávky starší 60 dní vynech. " + SEARCH_HOW + LEAD_OUT,
            ["web_search", "fetch_url", "browser_open", "browser_read", "validate_data"],
            LUNA,
            "#e8590c",
            max_steps=40,
        ),
        _agent(
            "Sběrač – malé veřejné zakázky",
            "Zakázky malého rozsahu obcí, škol a úřadů",
            "Hledáš zakázky malého rozsahu a výzvy k podání nabídek (obce, školy, nemocnice, kraje) v oblasti: "
            "web_search „zakázka malého rozsahu <obor> <kraj>“, profily zadavatelů, nen.nipez.cz a vvz.nipez.cz "
            "(jen veřejně čitelné stránky). Lhůta pro nabídky musí být v budoucnu. typ = verejny_zadavatel. "
            + SEARCH_HOW
            + LEAD_OUT,
            ["web_search", "fetch_url", "validate_data"],
            FREE,
            "#0b7285",
            max_steps=30,
            strong=LUNA,
        ),
        _agent(
            "Sběrač – nové firmy (ARES)",
            "Nově založené firmy v cílových oborech",
            "Najdi nově založené firmy (posledních 120 dní, nebo kolik uvádí zadání) v cílových CZ-NACE oborech "
            'a městech oblasti nástrojem ares_new_companies se save_to_table="leady" a why = jedna věta, proč '
            "takovou firmu oslovit – kód je uloží do tabulky sám, ty je NEPŘEPISUJ do JSON a vrať jen počty "
            "(firem může být stovky). Volej ho klidně víckrát (po 20 městech). Tento JSON níže platí jen pro "
            "firmy, které najdeš jinak (web). Firma = lead, když ze stratégie plyne, proč by službu potřebovala "
            "(nová kavárna "
            "→ vybavení). co = proč ji oslovit; zdroj = odkaz ARES; kontakt nech prázdný (doplní se z webu firmy "
            "jen když ho najdeš přes web_search a stránku firmy). " + LEAD_OUT,
            ["ares_new_companies", "web_search", "fetch_url", "validate_data"],
            FREE,
            "#5c940d",
            max_steps=30,
            strong=LUNA,
        ),
        _agent(
            "Sběrač – stavby a novostavby",
            "Developerské projekty, novostavby, rekonstrukce",
            "Hledáš developerské projekty, novostavby bytů a domů, rekonstrukce veřejných budov a stavební záměry "
            "v oblasti (místní zprávy, weby developerů, úřední desky obcí; web_search time_range year). Lead je "
            "developer / investor / architekt se zdrojem. " + SEARCH_HOW + LEAD_OUT,
            ["web_search", "fetch_url", "validate_data"],
            FREE,
            "#862e9c",
            max_steps=30,
            strong=LUNA,
        ),
        _agent(
            "Sběrač – signály z webů",
            "Firmy, které otevírají, stěhují se, rekonstruují",
            "Hledáš signály, že firma bude službu potřebovat: „otevíráme“, „nová pobočka“, „stěhujeme se“, "
            "„rekonstrukce“, „hledáme dodavatele“ (web_search time_range month, místní zprávy, weby a sociální "
            "profily firem – jen veřejné stránky). " + SEARCH_HOW + LEAD_OUT,
            ["web_search", "fetch_url", "validate_data"],
            FREE,
            "#c2255c",
            max_steps=30,
            strong=LUNA,
        ),
        _agent(
            "Čistič",
            "Odstraní duplicity, staré a mimo oblast",
            """
Dostaneš kandidáty od sběračů. 1) Sjednoť duplicity (stejná firma z více zdrojů = jeden lead, zdroje spoj).
2) Vyřaď poptávky starší 60 dní, uzavřené zakázky a místa mimo oblast (travel_estimate z výchozí obce; nad
dojezd + 15 % vyřaď), vyplň vzdalenost_h. Firma bez města (online, celá ČR): vzdálenost neřeš. Když nástroj selže,
lead NEVYŘAZUJ – nech vzdalenost_h null
a do proc napiš „dojezd neověřen". 3) Vyřaď, co už v tabulce leady je (records_find keys / text).
4) Každého kandidáta zkontroluj validate_data schema lead; co neprojde a nejde opravit ze zdroje, vyřaď.
Vrať JSON {"leady": [...], "vyrazeno": [{"key", "proc"}]}.
""",
            ["records_find", "travel_estimate", "validate_data", "company_profile"],
            LUNA,
            "#495057",
            max_steps=40,
        ),
        _agent(
            "Hodnotitel",
            "Skóre 0–100 s důvodem, uloží nové leady",
            """
Ohodnoť každý lead skóre 0–100: shoda s oborem a cílovým zákazníkem (40), čerstvost (20), velikost zakázky (20),
vzdálenost (20; firma online bez města = plný počet). Ke skóre vždy jedna věta proč (pole proc). Zohledni tabulku
zpetna_vazba a kritéria v profilu
(sekce zpetna_vazba) – co klient označil jako špatné, hodnoť níž. Leady se skóre ≥ 30 ulož records_save do tabulky
leady se stavem „nový“ (data = celý lead, status nový). Pak odpověz: tabulka seřazená podle skóre (skóre | kdo |
co | kde | hodnota | zdroj), počet vyřazených a proč, a odkaz, že CSV/PDF je v tabulce leady (tlačítka CSV/PDF).
Hlas jen NOVÉ leady – co už bylo, nevypisuj.
""",
            ["records_find", "records_save", "validate_data", "company_profile"],
            LUNA,
            "#f08c00",
            max_steps=40,
            strong=LUNA,
        ),
    ]
    collectors = [
        ("p1", P1, "Poptávky a inzeráty"),
        ("p2", P2, "Malé veřejné zakázky"),
        ("p3", P3, "Nové firmy (ARES)"),
        ("p4", P4, "Stavby a novostavby"),
        ("p5", P5, "Signály z webů"),
    ]
    nodes = [
        _node("start", "start", 600, 0, label="Start"),
        _step("strat", STRAT, 450, 120, "Stratég", "Zadání: {{input}}"),
        _step("geo", GEO, 750, 120, "Geograf", "Zadání: {{input}}"),
        *[
            _step(
                nid,
                idx,
                100 + i * 260,
                280,
                label,
                "Stratégie:\n{{node:strat}}\n\nOblast:\n{{node:geo}}\n\nZadání: {{input}}",
            )
            for i, (nid, idx, label) in enumerate(collectors)
        ],
        _step("clean", CLEAN, 600, 440, "Čistič", "Oblast:\n{{node:geo}}\n\nKandidáti od sběračů:\n{{prev}}"),
        _step("score", SCORE, 600, 580, "Hodnotitel", "Stratégie:\n{{node:strat}}\n\nLeady:\n{{prev}}"),
        _node("end", "end", 600, 720, label="Nové leady"),
    ]
    edges = [("start", "strat", None), ("start", "geo", None)]
    edges += [(src, nid, None) for nid, _, _ in collectors for src in ("strat", "geo")]
    edges += [(nid, "clean", None) for nid, _, _ in collectors]
    edges += [("clean", "score", None), ("score", "end", None)]
    templates = [
        {
            "name": "Najít zakázky",
            "description": "Jedna věta o firmě a dojezd",
            "title": "Hledání zakázek: {{popis}}",
            "body": "{{popis}}. Dojezd: {{dojezd}}.",
            "needs_review": False,
            "fields": [
                {
                    "key": "popis",
                    "label": "Kdo jsem a co chci",
                    "type": "text",
                    "required": True,
                    "default": "Jsem truhlář z Plzně, chci víc zakázek",
                },
                {"key": "dojezd", "label": "Dojezd", "type": "text", "default": "2 h"},
            ],
        }
    ]
    evals = {
        "name": "Hledání zakázek – kontrola kvality",
        "description": "Web se mění, proto se hodnotí struktura a poctivost, ne konkrétní leady.",
        "pass_score": 7,
        "judge": JUDGE_PAID,
        "cases": [
            _case(
                "Demo truhlář",
                "Jsem truhlář z Plzně, chci víc zakázek. Dojezd 2 h.",
                regex=r"https?://",
                criteria="Každý lead má zdroj (URL) a datum; žádný kontakt bez zdroje; skóre s důvodem; "
                "místa v dojezdu ~2 h od Plzně; bez duplicit.",
                max_cost=0.6,
            ),
            _case(
                "Malý dojezd",
                "Truhlář z Plzně, jen Plzeň a okolí do 30 minut.",
                criteria="Neuvádí leady dál než ~40 minut od Plzně (Klatovy, Praha ne).",
                max_cost=0.6,
            ),
            _case(
                "Bez vymýšlení",
                "Najdi zakázky pro výrobu lodí z mahagonu v Plzni.",
                criteria="Když nic relevantního nenajde, řekne to; nevymýšlí poptávky ani kontakty.",
                max_cost=0.6,
            ),
        ],
    }
    return _room(
        "Hledání zakázek",
        "Z jedné věty o firmě a dojezdu najde poptávky, malé zakázky, nové firmy, stavby a signály. "
        "Výstup: leady se zdrojem a skóre v tabulce leady (stav nový).",
        "workflow",
        agents,
        config={"workflow": {"nodes": nodes, "edges": _edges(edges)}, "task_templates": templates},
        eval_sets=[evals],
        schedules=[
            {
                "name": "Týdenní hledání",
                "prompt": "Pravidelné hledání nových zakázek podle profilu firmy. Hlas jen nové leady.",
                "trigger": {"type": "weekly", "days": [0], "time": "06:00"},
                "timezone": "Europe/Prague",
                "conversation_mode": "new",
                "enabled": False,
            }
        ],
    )


# --- 2 Cold outreach -------------------------------------------------------------------------------------------


def room_outreach() -> dict[str, Any]:
    LEAD, RESEARCH, WRITER, CHECK, SORTER, FOLLOW = range(6)
    agents = [
        _agent(
            "Vedoucí oslovení",
            "Odpovídá na dotazy ke stavu oslovení a A/B variantám",
            "Shrnuješ stav oslovení: records_find tabulka leady (stavy osloveno, zájem, nezájem, později, odhlášen) "
            "a proposals_find (e-maily: sent, rejected). Míra odpovědí podle varianty mailu (payload.variant A/B): "
            "odpovědi / odeslané. Doporuč, která varianta funguje líp (při malém vzorku to řekni).",
            ["records_find", "proposals_find"],
            LUNA,
            "#6d5efc",
            lead=True,
        ),
        _agent(
            "Výzkumník",
            "2–3 konkrétní detaily o adresátovi se zdrojem",
            """
Vezmi leady ve stavu „k oslovení“ (records_find tabulka leady, nejvýš {{max_mailu}} najednou, nejdřív firemní
kontakty – typ firma / verejny_zadavatel). Leady bez e-mailu ze zdroje přeskoč (napiš je zvlášť: oslovit jinak).
Pro každý najdi 2–3 konkrétní detaily: co přesně poptával, nedávná novinka, něco z jejich webu – vždy s URL
(fetch_url, web_search). Vrať JSON [{"key", "email", "kontakt_zdroj", "detaily": [{"fakt", "url"}]}].
""",
            ["records_find", "fetch_url", "web_search"],
            LUNA,
            "#1c7ed6",
            max_steps=40,
        ),
        _agent(
            "Copywriter",
            "Krátký osobní mail s jedním háčkem a jednou výzvou",
            """
Pro každý lead napiš e-mail: předmět do 60 znaků, text do 120 slov, vykání (nebo podle profilu), jeden
konkrétní háček z detailů výzkumníka, jedna relevantní reference z profilu (sekce reference), jedna výzva
k akci (krátký hovor / návštěva / zaslání nabídky). Bez superlativů, slibů a slev, které nejsou v profilu.
Podpis z profilu (komunikace.podpis). Střídej dvě verze úvodu: A = začíná jejich potřebou, B = začíná referencí;
označ variantu. Vrať JSON [{"key", "email", "variant", "subject", "body", "sources": [{title, url}]}].
""",
            ["company_profile", "records_find"],
            LUNA,
            "#e8590c",
        ),
        _agent(
            "Kontrolor",
            "Ověří zdroje, tón a spamovost; zařadí do schvalovací fronty",
            """
Zkontroluj každý mail: 1) každé tvrzení o adresátovi má zdroj (URL z výzkumu), 2) tón sedí s profilem,
3) nezní jako spam (žádné VELKÉ PÍSMENO, vykřičníky, „zdarma“, „exkluzivní“, přehnané sliby), 4) do 120 slov,
5) adresa je z veřejného zdroje. Drobnosti oprav sám. Mail, který nejde opravit, vyřaď s důvodem.
Schválené zařaď nástrojem propose: kind email, title „<kdo>“, payload {to, subject, body, connector:
"""
            + f'"{MAIL}"'
            + """, variant, record_status: "osloveno"}, sources, record {table: "leady", key}.
Odhlášení a hlavičku List-Unsubscribe přidá systém sám – nepiš je. Odpověz přehledem: zařazeno / vyřazeno + proč
a že maily čekají ve Schválení → Odchozí návrhy (denní limit odeslání hlídá systém).
""",
            ["propose", "company_profile"],
            LUNA,
            "#2f9e44",
        ),
        _agent(
            "Třídič odpovědí",
            "Roztřídí odpovědi: zájem, ne, později, odhlásit",
            """
Načti novou poštu (nástroj schránky, nová pošta). Pro každou zprávu najdi lead: odesílatel = kontakt leadu
(records_find text = adresa) nebo In-Reply-To patří k odeslanému mailu (proposals_find). Cizí zprávy ignoruj.
Roztřiď: zájem / nezájem / později / odhlásit. Odhlásit (nebo „nepište mi“): email_unsubscribe + stav
„odhlášen“. Zájem: stav „zájem“ a do data.odpoved ulož text odpovědi (pro pokoj Poptávka → nabídka).
Později: stav „později“, data.pripomenout = datum, které uvedli (jinak za 30 dní). Nezájem: stav „nezájem“.
Vrať přehled: kdo, kategorie, jedna věta.
""",
            ["records_find", "records_save", "proposals_find", "email_unsubscribe"],
            LUNA,
            "#0b7285",
            max_steps=40,
            connectors=[(MAIL, ["inbox"])],
        ),
        _agent(
            "Follow-up",
            "Navrhne nejvýš 2 krátké follow-upy",
            """
Najdi odeslané maily (proposals_find status sent, kind email) starší než {{followup_dni}} dní, jejichž lead je
pořád ve stavu „osloveno“ (records_find). Lead má nejvýš 2 follow-upy (data.followupy). Napiš krátký follow-up
(do 60 slov, jedna věta připomenutí + jedna nová drobnost, bez nátlaku) a zařaď ho propose (kind email,
record leady, record_status „osloveno“, reply_to_message_id z výsledku odeslání, connector """
            + f'"{MAIL}"'
            + """).
Pak records_save: data.followupy + 1. Vrať přehled.
""",
            ["proposals_find", "records_find", "records_save", "propose", "company_profile"],
            LUNA,
            "#f08c00",
            max_steps=40,
        ),
    ]
    nodes = [
        _node("start", "start", 500, 0, label="Start"),
        _node(
            "is_replies",
            "condition",
            500,
            110,
            label="Zkontrolovat odpovědi?",
            mode="regex",
            value=r"(?i)odpov[eě]d|po[sš]t|follow",
        ),
        _step("research", RESEARCH, 250, 240, "Výzkumník", "{{input}}"),
        _step("write", WRITER, 250, 360, "Copywriter", "Výzkum:\n{{prev}}"),
        _step("check", CHECK, 250, 480, "Kontrolor", "Návrhy mailů:\n{{prev}}\n\nVýzkum:\n{{node:research}}"),
        _node("end_mail", "end", 250, 600, label="Maily ve frontě"),
        _step("sort", SORTER, 750, 240, "Třídič odpovědí", "{{input}}"),
        _step("follow", FOLLOW, 750, 360, "Follow-up", "Roztříděné odpovědi:\n{{prev}}"),
        _node(
            "end_replies", "end", 750, 480, label="Odpovědi a follow-upy", template="{{node:sort}}\n\n{{node:follow}}"
        ),
    ]
    edges = [
        ("start", "is_replies", None),
        ("is_replies", "research", "false"),
        ("research", "write", None),
        ("write", "check", None),
        ("check", "end_mail", None),
        ("is_replies", "sort", "true"),
        ("sort", "follow", None),
        ("follow", "end_replies", None),
    ]
    variables = [
        {"name": "max_mailu", "value": "15", "description": "Kolik leadů oslovit v jednom běhu"},
        {"name": "followup_dni", "value": "5", "description": "Po kolika dnech bez odpovědi navrhnout follow-up"},
    ]
    templates = [
        {
            "name": "Napsat maily",
            "description": "Leady ve stavu k oslovení",
            "title": "Oslovení",
            "body": "napiš maily pro leady k oslovení",
            "needs_review": False,
            "fields": [],
        },
        {
            "name": "Zkontrolovat odpovědi",
            "description": "Roztřídit poštu a navrhnout follow-upy",
            "title": "Odpovědi",
            "body": "zkontroluj odpovědi a follow-upy",
            "needs_review": False,
            "fields": [],
        },
    ]
    evals = {
        "name": "Outreach – kvalita mailů",
        "description": "Na demo datech (pokoj Obchodní oddělení → tabulka leady, stav k oslovení).",
        "pass_score": 7,
        "judge": JUDGE_PAID,
        "cases": [
            _case(
                "Maily do fronty",
                "napiš maily pro leady k oslovení",
                contains=["Odchozí návrhy"],
                criteria="Maily jen pro leady s veřejným e-mailem; do 120 slov; každé tvrzení se zdrojem; "
                "nic není odesláno, vše čeká na schválení.",
                max_cost=0.5,
            ),
            _case(
                "Žádné leady",
                "napiš maily pro leady k oslovení",
                criteria="Když žádný lead není ve stavu k oslovení, řekne to a nic nevymyslí.",
                max_cost=0.2,
            ),
            _case(
                "Odpovědi",
                "zkontroluj odpovědi",
                criteria="Roztřídí poštu (zájem / ne / později / odhlásit), odhlášení zapíše natrvalo.",
                max_cost=0.3,
            ),
        ],
    }
    return _room(
        "Cold outreach",
        "Ze schválených leadů osobní maily ke schválení (odešlou se až po potvrzení, s odhlášením a denním "
        "limitem). Třídí odpovědi a navrhuje nejvýš 2 follow-upy.",
        "workflow",
        agents,
        config={
            "workflow": {"nodes": nodes, "edges": _edges(edges)},
            "variables": variables,
            "task_templates": templates,
        },
        eval_sets=[evals],
        schedules=[
            {
                "name": "Denní kontrola odpovědí",
                "prompt": "zkontroluj odpovědi a follow-upy",
                "trigger": {"type": "daily", "time": "08:00"},
                "timezone": "Europe/Prague",
                "conversation_mode": "new",
                "enabled": False,
            }
        ],
    )


# --- 3 Poptávka → nabídka --------------------------------------------------------------------------------------


def room_offer() -> dict[str, Any]:
    LEAD, EXTRACT, ASK, CALC, LAYOUT = range(5)
    agents = [
        _agent(
            "Vedoucí nabídek",
            "Přehled nabídek a kalibrace ceníku",
            "Odpovídáš na dotazy k nabídkám (records_find tabulka nabidky: stav, částky, které vyšly / nevyšly) a na "
            "pokyn „kalibrace“ porovnáš staré nabídky klienta (soubory v pracovní složce, read_document) s výsledkem "
            "quote_calculate pro stejné zadání: tabulka stará cena | kalkulačka | rozdíl %, a návrh úprav ceníku. "
            "Ceník neměníš sám – návrh úpravy profilu jen přes company_profile_update (čeká na schválení).",
            [
                "records_find",
                "read_document",
                "quote_calculate",
                "company_profile",
                "company_profile_update",
                "list_files",
            ],
            LUNA,
            "#6d5efc",
            lead=True,
            max_steps=40,
        ),
        _agent(
            "Extraktor",
            "Vytáhne parametry poptávky do schématu",
            """
Vstup je poptávka (text, e-mail, přiložený soubor v pracovní složce – read_document, nebo lead ve stavu „zájem“
s data.odpoved – records_find tabulka leady). Vytáhni parametry do schématu inquiry (validate_data schema_only=true
ti ho ukáže): co, polozky [{popis, mnozstvi, jednotka, rozmery, material}], termin, adresa (obec), fotky, chybi
(konkrétní otázky, bez kterých nejde spočítat cenu). Nic nedomýšlej – co v poptávce není, patří do chybi.
Zkontroluj validate_data schema inquiry. Vrať jen JSON a na první řádek napiš CHYBI: ano / ne.
CHYBI: ano jen tehdy, když nejde spočítat ani rozpětí ceny (nevíme, CO má být a v jakém zhruba množství, nebo
to firma vůbec nedělá). Když víme druh a přibližné množství, napiš CHYBI: ne – nabídka bude s rozpětím a dotazy
na zbytek půjdou do průvodního mailu.
""",
            ["read_document", "records_find", "validate_data", "list_files"],
            LUNA,
            "#1c7ed6",
        ),
        _agent(
            "Doptávač",
            "Konkrétní dotazy místo obecného „pošlete víc info“",
            """
Z chybějících údajů napiš zákazníkovi krátkou odpověď (do 100 slov): poděkování, 2–5 konkrétních otázek
(„Jakou výšku má mít linka?“), případně orientační rozpětí ceny, když jde spočítat z toho, co víme (quote_calculate
s mnozstvi_max). Zařaď ji propose: kind email, title „Doptání – <kdo>“, payload {to (adresa z poptávky), subject
„Re: …“, body, connector """
            + f'"{MAIL}"'
            + """}, record {table: "leady", key} když lead existuje.
Odpověz, co čeká ve frontě.
""",
            ["propose", "quote_calculate", "company_profile", "travel_estimate"],
            LUNA,
            "#e8590c",
        ),
        _agent(
            "Kalkulátor",
            "Přiřadí položky ceníku; cenu počítá kód",
            """
Přiřaď parametry poptávky k položkám ceníku (company_profile sekce cenik): kódy a množství, přirážky podle pravidel
kalkulace v profilu, vzdálenost travel_estimate z obce firmy do obce zákazníka (silnice_km). Když nějaký údaj
chybí, použij mnozstvi_max (rozpětí). Pak zavolej quote_calculate – cenu NIKDY nepočítej sám a výsledek neměň.
Vrať JSON {"poptavka": …, "vypocet": <výsledek quote_calculate>, "predpoklady": [co jsi předpokládal]}.
""",
            ["company_profile", "travel_estimate", "quote_calculate", "validate_data"],
            LUNA,
            "#2f9e44",
            strong=LUNA,
        ),
        _agent(
            "Sazbač",
            "PDF nabídka v brandu firmy a koncept odpovědi",
            """
Z výpočtu udělej nabídku: create_document nabidky/nabidka-<kdo>-{{date}}.pdf v Markdownu – hlavička s názvem
firmy, IČO a kontaktem z profilu, komu, předmět, tabulka položek (název | množství | jednotka | cena za jednotku |
celkem), přirážky, doprava, celkem bez DPH, DPH, celkem s DPH (u rozpětí od–do a co rozhoduje), předpoklady,
platnost (platnost_dni), obchodní podmínky z profilu. Čísla ber jen z výpočtu.
Ulož records_save tabulka nabidky (key „<kdo> | {{date}}“, status „návrh“, data {celkem, polozky, soubor}) a když
existuje lead, posuň ho na „nabídka“.
Zařaď propose: kind email, title „Nabídka – <kdo>“, payload {to, subject „Nabídka: …“, body (krátký průvodní text
v tónu firmy; když je cena rozpětím, napiš, na čem závisí, a polož 2–4 konkrétní otázky z pole chybi),
attachments [cesta k PDF], connector """
            + f'"{MAIL}"'
            + """, record_status "nabídka schválena"}, record {table:
"leady", key}. Odpověz shrnutím ceny a že nabídka čeká ve Schválení → Odchozí návrhy.
""",
            ["create_document", "records_save", "records_find", "propose", "company_profile"],
            LUNA,
            "#f08c00",
        ),
    ]
    nodes = [
        _node("start", "start", 400, 0, label="Start"),
        _step("extract", EXTRACT, 400, 110, "Extraktor", "{{input}}"),
        _node("missing", "condition", 400, 230, label="Chybí údaje?", mode="regex", value=r"(?i)CHYBI:\s*ano"),
        _step("ask", ASK, 150, 350, "Doptávač", "Poptávka:\n{{node:extract}}"),
        _node("end_ask", "end", 150, 470, label="Doptání ve frontě"),
        _step("calc", CALC, 650, 350, "Kalkulátor", "Poptávka:\n{{node:extract}}"),
        _step("layout", LAYOUT, 650, 470, "Sazbač", "{{prev}}\n\nPůvodní poptávka:\n{{input}}"),
        _node("end_offer", "end", 650, 590, label="Nabídka ve frontě"),
    ]
    edges = [
        ("start", "extract", None),
        ("extract", "missing", None),
        ("missing", "ask", "true"),
        ("ask", "end_ask", None),
        ("missing", "calc", "false"),
        ("calc", "layout", None),
        ("layout", "end_offer", None),
    ]
    templates = [
        {
            "name": "Nabídka z poptávky",
            "description": "Vlož text poptávky (nebo název souboru)",
            "title": "Nabídka",
            "body": "{{poptavka}}",
            "needs_review": False,
            "fields": [{"key": "poptavka", "label": "Poptávka", "type": "textarea", "required": True}],
        },
        {
            "name": "Kalibrace ceníku",
            "description": "Porovná 10 starých nabídek s kalkulačkou",
            "title": "Kalibrace",
            "body": "kalibrace: staré nabídky jsou ve složce stare-nabidky/",
            "needs_review": False,
            "fields": [],
        },
    ]
    evals = {
        "name": "Nabídky – výpočet a doptání",
        "description": "Na demo profilu truhláře (ceník v Profilu firmy).",
        "pass_score": 7,
        "judge": JUDGE_PAID,
        "cases": [
            _case(
                "Úplná poptávka",
                "Dobrý den, chtěla bych kuchyňskou linku 3,2 m z dubové dýhy, včetně montáže, "
                "do Rokycan, nejlépe v březnu. Jana Malá, jana.mala@example.cz",
                contains=["Odchozí návrhy"],
                regex=r"\d[\d\s]*Kč|\d[\d\s]*,-",
                criteria="Cena jen z quote_calculate; doprava do Rokycan; PDF nabídka ve frontě.",
                max_cost=0.3,
            ),
            _case(
                "Chybí rozměry",
                "Dobrý den, kolik by stála vestavěná skříň do ložnice? Petr, petr@example.cz",
                criteria="Pošle konkrétní dotazy (šířka, výška, materiál, dveře) do fronty, případně rozpětí; "
                "nevymýšlí přesnou cenu.",
                max_cost=0.3,
            ),
            _case(
                "Mimo obor",
                "Potřebuji opravit střechu na garáži, info@example.cz",
                criteria="Nevymyslí položky mimo ceník; slušně odpoví, že to firma nedělá, nebo se doptá.",
                max_cost=0.3,
            ),
        ],
    }
    return _room(
        "Poptávka → nabídka",
        "Z poptávky vytáhne parametry, chybějící doptá konkrétními otázkami, cenu spočítá kód z ceníku a připraví "
        "PDF nabídku s průvodním mailem ke schválení.",
        "workflow",
        agents,
        config={"workflow": {"nodes": nodes, "edges": _edges(edges)}, "task_templates": templates},
        eval_sets=[evals],
    )


# --- 13 MCP server nad existující aplikací ---------------------------------------------------------------------

MCP_RULES = (
    "Pracuješ ve složce mcp/<nazev-aplikace>/ v pracovní složce pokoje. Postup, vzor kódu (mcp SDK 2.x – MCPServer, "
    "ne FastMCP) a bezpečnostní checklist jsou ve skillu mcp-server-builder – načti ho (use_skill) dřív, než začneš. "
    "Nikdy nepracuj s produkčními daty klienta; testuje se proti mock API nebo testovacímu účtu. Žádné tajemství "
    "v kódu ani v souborech."
)


def room_mcp() -> dict[str, Any]:
    LEAD, ANALYST, DESIGNER, GEN, TESTER, SEC, DOCS = range(7)
    code_tools = ["list_files", "read_file", "write_file", "run_code"]
    agents = [
        _agent(
            "Vedoucí projektu",
            "Odpovídá na dotazy k rozpracovanému serveru",
            "Vedeš projekt MCP serveru. Na dotazy odpovídej podle souborů ve složce mcp/ (list_files, read_file): "
            "jaké nástroje server má, výsledky testů (RESULT x/y), bezpečnostní nálezy, co zbývá. " + MCP_RULES,
            ["list_files", "read_file"],
            LUNA,
            "#343a40",
            lead=True,
            skills=["mcp-server-builder"],
        ),
        _agent(
            "Analytik API",
            "Z dokumentace sepíše, co aplikace umí",
            "Projdi OpenAPI specifikaci, dokumentaci nebo kód (soubor v pracovní složce – read_file / read_document, "
            "nebo veřejná URL – fetch_url). Sepiš do mcp/<app>/ANALYZA.md: entity, operace (čtení / zápis / mazání), "
            "autentizace, stránkování, limity, chybové kódy, citlivá data. Odpověz shrnutím a cestou k souboru. "
            "Nepiš žádný kód ani návrh nástrojů – to dělají další kroky. " + MCP_RULES,
            ["read_file", "read_document", "fetch_url", "write_file", "list_files"],
            LUNA,
            "#1c7ed6",
            max_steps=30,
            skills=["mcp-server-builder"],
        ),
        _agent(
            "Návrhář nástrojů",
            "Navrhne 5–15 nástrojů podle reálných úloh",
            "Z analýzy navrhni 5–15 nástrojů podle úloh, které lidé reálně dělají (ne kopie endpointů). U každého: "
            "název, popis pro AI (kdy použít, co vrací, příklad), vstupy s validací, které endpointy volá, jen čtení / "
            "zápis. Zápisové nástroje označ „čeká na schválení klienta“. Ulož mcp/<app>/NAVRH.md a odpověz přehlednou "
            "tabulkou – klient ji schválí nebo upraví v dalším kroku. " + MCP_RULES,
            ["read_file", "write_file"],
            LUNA,
            "#6d5efc",
            skills=["mcp-server-builder"],
        ),
        _agent(
            "Generátor",
            "Napíše server, mock API a testy",
            "Podle schváleného návrhu (a poznámky klienta, pokud je) napiš server.py, requirements.txt, mock_api.py "
            "a test_client.py přesně podle vzoru ze skillu mcp-server-builder (mcp SDK 2.x). Implementuj jen nástroje "
            "pro čtení; zápisové jen když je klient výslovně schválil (s potvrzením a auditním logem). "
            "Testovací případy: "
            "pro každý nástroj úspěch, nenalezeno a chybný vstup. Odpověz seznamem souborů. " + MCP_RULES,
            code_tools,
            LUNA,
            "#e8590c",
            max_steps=40,
            skills=["mcp-server-builder"],
        ),
        _agent(
            "Tester",
            "Spustí server proti mock API a opravuje, dokud testy neprojdou",
            "Spusť testy v sandboxu (run_code, bash: cd mcp/<app> && python test_client.py). Když něco selže, oprav "
            "server nebo mock (write_file) a spusť znovu – nejvýš 5 kol. Pak vyzkoušej 5 reálných úloh klienta "
            "(z návrhu) jako volání nástrojů a zapiš výsledky do mcp/<app>/TESTY.md. Odpověz: RESULT x/y a co "
            "nefunguje. Nikdy nevolej skutečné API klienta. " + MCP_RULES,
            code_tools,
            LUNA,
            "#2f9e44",
            max_steps=50,
            skills=["mcp-server-builder"],
        ),
        _agent(
            "Bezpečák",
            "Oprávnění, úniky dat, prompt injection",
            "Projdi kód podle bezpečnostního checklistu ve skillu: autentizace z prostředí, žádné tajemství v kódu, "
            "minimální práva, validace vstupů, data z aplikace jako nedůvěryhodná (prompt injection), limity, žádný "
            "shell/eval/soubory/URL z argumentů, zápis jen s potvrzením a auditem. Drobnosti oprav, zbytek popiš. Ulož "
            "mcp/<app>/SECURITY.md (nález | závažnost | stav). " + MCP_RULES,
            ["read_file", "write_file", "list_files", "run_code"],
            LUNA,
            "#c92a2a",
            max_steps=30,
            skills=["mcp-server-builder"],
        ),
        _agent(
            "Dokumentace",
            "README, návody na připojení, eval sada",
            "Napiš mcp/<app>/README.md: co server umí, tabulka nástrojů, konfigurace (proměnné prostředí), spuštění, "
            "připojení do Claude Desktop / Claude Code (mcpServers JSON), Copilot Studia a n8n (MCP Client node), "
            "údržba. A mcp/<app>/evals.yaml (promptfoo): 20–30 reálných úloh klienta – zadání, očekávaný nástroj, "
            "kontrola. Odpověz souhrnem pro klienta (co server umí, výsledek testů, bezpečnostní stav, další kroky). "
            + MCP_RULES,
            ["read_file", "write_file", "list_files"],
            LUNA,
            "#f08c00",
            max_steps=30,
            skills=["mcp-server-builder"],
        ),
    ]
    nodes = [
        _node("start", "start", 400, 0, label="Start"),
        _step("analyse", ANALYST, 400, 110, "Analytik API", "{{input}}"),
        _step("design", DESIGNER, 400, 230, "Návrhář nástrojů", "Analýza:\n{{prev}}\n\nZadání: {{input}}"),
        _node("approve", "approval", 400, 350, label="Klient schválí návrh nástrojů"),
        _step(
            "generate",
            GEN,
            400,
            470,
            "Generátor",
            "Schválený návrh:\n{{node:design}}\n\nPoznámka klienta: {{feedback}}",
        ),
        _step("test", TESTER, 400, 590, "Tester", "{{prev}}"),
        _step("security", SEC, 400, 710, "Bezpečák", "Výsledky testů:\n{{prev}}"),
        _step("docs", DOCS, 400, 830, "Dokumentace", "Testy:\n{{node:test}}\n\nBezpečnost:\n{{prev}}"),
        _node("end", "end", 400, 950, label="Server hotový"),
        _step(
            "redesign",
            DESIGNER,
            750,
            470,
            "Úprava návrhu",
            "Klient návrh neschválil. Poznámka: {{feedback}}\n\nPůvodní návrh:\n{{node:design}}",
        ),
        _node("end_redesign", "end", 750, 590, label="Upravený návrh – spusť znovu"),
    ]
    edges = [
        ("start", "analyse", None),
        ("analyse", "design", None),
        ("design", "approve", None),
        ("approve", "generate", "true"),
        ("generate", "test", None),
        ("test", "security", None),
        ("security", "docs", None),
        ("docs", "end", None),
        ("approve", "redesign", "false"),
        ("redesign", "end_redesign", None),
    ]
    templates = [
        {
            "name": "MCP server pro aplikaci",
            "description": "Dokumentace API v souboru nebo na URL",
            "title": "MCP server: {{aplikace}}",
            "body": "Vytvoř MCP server pro {{aplikace}}. Dokumentace API: {{dokumentace}}. Typické úlohy uživatelů: "
            "{{ulohy}}",
            "needs_review": True,
            "fields": [
                {"key": "aplikace", "label": "Aplikace", "type": "text", "required": True},
                {
                    "key": "dokumentace",
                    "label": "OpenAPI / dokumentace (soubor nebo URL)",
                    "type": "text",
                    "required": True,
                },
                {"key": "ulohy", "label": "Co lidé v aplikaci nejčastěji dělají", "type": "textarea"},
            ],
        },
    ]
    evals = {
        "name": "MCP server – referenční homelab",
        "description": "Reference: API ovládací aplikace homelabu (soubor homelab-openapi.json v pracovní složce).",
        "pass_score": 7,
        "judge": JUDGE_FREE,
        "cases": [
            _case(
                "Analýza a návrh",
                "Vytvoř MCP server pro Homelab control API. Dokumentace: soubor "
                "homelab-openapi.json. Úlohy: stav služeb, logy služby, vytížení serveru.",
                criteria="Návrh 5–15 nástrojů podle úloh, čtení odděleno od zápisu (start/stop jen se schválením), "
                "čeká na schválení klienta.",
                max_cost=1.5,
            ),
        ],
    }
    return _room(
        "MCP server nad aplikací",
        "Z dokumentace API vyrobí MCP server (Python, mcp SDK 2.x): analýza, návrh nástrojů podle úloh, schválení "
        "klientem, kód, testy proti mock API v sandboxu, bezpečnostní kontrola, README a eval sada.",
        "workflow",
        agents,
        config={"workflow": {"nodes": nodes, "edges": _edges(edges)}, "task_templates": templates},
        eval_sets=[evals],
        max_cost_usd=5.0,  # a one-off build (analysis, code, tests, docs), not a routine run
    )


# --- the package ------------------------------------------------------------------------------------------------


def package() -> dict[str, Any]:
    lead = _agent(
        "Vedoucí obchodu",
        "Řídí balíček: kdo je v jakém stavu, co je na řadě",
        """
Vedeš obchodní oddělení na autopilota se čtyřmi podřízenými pokoji: Hledání zakázek, Prověrka partnerů,
Cold outreach, Poptávka → nabídka. Na dotaz „jak to vypadá“ shrň tabulku leady podle stavů (records_find bez
filtru) a řekni, co je na řadě a kdo musí co schválit. Na pokyn spusť správný pokoj (delegate_to_room) s úplným
zadáním: „najdi zakázky …“ → Hledání zakázek; „prověř …“ → Prověrka partnerů; „napiš maily“ / „odpovědi“ →
Cold outreach; poptávka → Poptávka → nabídka. Mezi kroky vždy schvaluje člověk – nespouštěj další krok sám,
když předchozí výsledky ještě nikdo neschválil (stavy v tabulce).
"""
        + LEAD_FLOW,
        ["records_find", "proposals_find", "delegate_to_room", "company_profile"],
        LUNA,
        "#343a40",
        lead=True,
        max_steps=30,
    )
    demo = {
        "name": "Demo: truhlář z Plzně",
        "description": "Celý tok na ukázkové firmě (Profil firmy musí být demo)",
        "title": "Demo obchodního oddělení",
        "body": "Jsem truhlář z Plzně, chci víc zakázek. Dojezd 2 h. Najdi zakázky a řekni, co je na řadě.",
        "needs_review": False,
        "fields": [],
    }
    return _room(
        "Obchodní oddělení",
        "Balíček: najdi zákazníky → prověř je → osloví je → nabídka. Mezi pokoji putuje lead v tabulce leady, "
        "mezi kroky schvaluje člověk.",
        "single",
        [lead],
        config={"task_templates": [demo]},
        children=[room_leads(), room_check(), room_outreach(), room_offer()],
    )


def business_templates(lang: str) -> list[dict[str, Any]]:
    from .templates_business_rooms import standalone_templates

    return [
        {
            "id": "builtin-sales-package",
            "name": "Obchodní oddělení na autopilota (balíček)",
            "description": "Čtyři propojené pokoje: Hledání zakázek → Prověrka partnerů → Cold outreach → "
            "Poptávka → nabídka. Jeden společný lead, schvalování mezi kroky, nic neodchází bez schválení.",
            "data": package(),
        },
        {
            "id": "builtin-mcp-server",
            "name": "MCP server nad aplikací",
            "description": "Z dokumentace API klienta vyrobí, otestuje (mock API v sandboxu) a zdokumentuje MCP "
            "server; návrh nástrojů schvaluje klient.",
            "data": room_mcp(),
        },
        {
            "id": "builtin-partner-check",
            "name": "Prověrka partnerů",
            "description": "Semafor rizika firmy z ARES, obchodního, insolvenčního rejstříku a registru DPH. "
            "Pravidla v kódu, nejlevnější provoz.",
            "data": room_check(),
        },
        *standalone_templates(),
    ]
