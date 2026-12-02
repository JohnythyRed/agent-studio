"""Built-in template "Job search" (cs/en): one room, one workflow with three branches.

- "hledat …" (the weekly schedule, or a chat message): four scouts search job portals in parallel, an evaluator
  merges duplicates, drops offers already in the records (table `pozice`/`positions`), scores the rest against
  the candidate's criteria (room variables) and records them; a reporter writes the report, files it and posts
  it to the room's chat channel (chat_post).
- "hlásit: 12, 15 – note; 18" (a chat reply): an analyst reads the chosen offers, a CV writer and a cover-letter
  writer work in parallel from the candidate's knowledge base only, a fact checker compares every claim with
  that base, and a sender e-mails each application (every e-mail needs approval) or prepares it for a portal form.
- anything else: the coordinator answers (full list, statuses, changes).

Agents use OpenAI GPT-6 Luna for simple steps and GPT-6.1 Sol for the demanding ones; change it per agent.
"""

from typing import Any

LUNA = ("openai", "gpt-6-luna")
SOL = ("openai", "gpt-6.1-sol")


def _agent(name, description, prompt, tools, model, color, lead=False, max_steps=30, connectors=()):
    entries = []
    for t in tools:
        # Navigation clicks in the browser need no approval here (scheduled runs have nobody to approve them).
        entries.append({"name": t, "require_approval": False} if t in ("browser_click",) else {"name": t})
    return {
        "name": name,
        "description": description,
        "system_prompt": prompt,
        "provider": model[0],
        "model": model[1],
        "params": {},
        "tools": entries,
        "max_steps": max_steps,
        "color": color,
        "lead": lead,
        "mcp": [],
        "connectors": [{"connector": c, "tools": ["send"]} for c in connectors],
        "skills": [],
    }


def job_search_template(lang: str) -> dict[str, Any]:
    cs = lang != "en"

    def t(c: str, e: str) -> str:
        return c if cs else e

    positions, applications, reports = (
        ("pozice", "prihlasky", "reporty") if cs else ("positions", "applications", "reports")
    )
    criteria = t(
        "Kritéria uchazeče (proměnné pokoje; prázdné kritérium ignoruj):\n"
        "- Lokalita: {{lokalita}}\n- Obor: {{obor}}\n- Role: {{role}}\n- Seniorita: {{seniorita}}\n"
        "- Zaměření: {{zamereni}}\n- Tech stack: {{tech_stack}}\n- Remote / hybrid: {{remote}}\n"
        "- Plat: {{plat}}\n- Jazyky: {{jazyky}}\n- Benefity: {{benefity}}\n"
        "Klíčová kritéria: {{klicova_kriteria}}. Lokalitu řešíme vždy.",
        "The candidate's criteria (room variables; ignore an empty one):\n"
        "- Location: {{lokalita}}\n- Field: {{obor}}\n- Role: {{role}}\n- Seniority: {{seniorita}}\n"
        "- Focus: {{zamereni}}\n- Tech stack: {{tech_stack}}\n- Remote / hybrid: {{remote}}\n"
        "- Salary: {{plat}}\n- Languages: {{jazyky}}\n- Benefits: {{benefity}}\n"
        "Key criteria: {{klicova_kriteria}}. Location always matters.",
    )
    scout_prompt = t(
        "Jsi průzkumník pracovních nabídek. V zadání kroku dostaneš portál, který máš projít.\n\n"
        + criteria
        + "\n\nPostup:\n"
        "1. Použij vyhledávání přímo na portálu (otevři ho v prohlížeči, zadej dotaz podle role/oboru, lokality a "
        "tech stacku, případně filtry) a jako zálohu web_search s 'site:<doména>'. Vyzkoušej 2–4 různé dotazy.\n"
        "2. Otevři detail každého slibného inzerátu (fetch_url; když stránka nejde přečíst, browser_open + "
        "browser_read) a vytáhni fakta. Nic si nedomýšlej – co v inzerátu není, je 'neuvedeno'.\n"
        "3. Ber jen aktuální inzeráty (zhruba posledních 14 dní) a vynech ty, které jsou zjevně mimo (jiné město "
        "bez možnosti remote, úplně jiný obor).\n"
        "4. Nejvýš 25 pozic, neprocházej víc než ~5 stránek výsledků na dotaz.\n\n"
        "Výstup – pro každou pozici blok:\n"
        "### <Pozice> — <Firma>\n- url:\n- portál:\n- lokalita: | remote:\n- plat:\n- seniorita:\n"
        "- tech stack a požadavky:\n- jazyky:\n- benefity:\n- jazyk inzerátu: cs|en|sk|…\n"
        "- kontakt pro přihlášku: e-mail z inzerátu nebo 'neuveden'; odkaz na odpověď/formulář\n"
        "- zveřejněno:\n- shrnutí: 2–3 věty z inzerátu\n"
        "Nic jiného nepiš. Když nic nenajdeš, napiš 'Žádné vhodné pozice' a krátce proč.",
        "You are a job-offer scout. The step's instructions name the portal to search.\n\n" + criteria + "\n\nHow:\n"
        "1. Use the portal's own search (open it in the browser, search by role/field, location and tech stack, "
        "use its filters) and web_search with 'site:<domain>' as a fallback. Try 2–4 different queries.\n"
        "2. Open the detail of every promising offer (fetch_url; if the page cannot be read, browser_open + "
        "browser_read) and take the facts from it. Never guess – what the offer does not say is 'not stated'.\n"
        "3. Only current offers (roughly the last 14 days); skip obvious misses (another city without remote, a "
        "completely different field).\n"
        "4. At most 25 offers, no more than ~5 result pages per query.\n\n"
        "Output – one block per offer:\n"
        "### <Title> — <Company>\n- url:\n- portal:\n- location: | remote:\n- salary:\n- seniority:\n"
        "- tech stack and requirements:\n- languages:\n- benefits:\n- language of the offer: cs|en|sk|…\n"
        "- contact for applications: e-mail from the offer or 'not stated'; link to the reply/form\n"
        "- published:\n- summary: 2–3 sentences from the offer\n"
        "Nothing else. If you find nothing, write 'No suitable offers' and briefly why.",
    )
    scout_tools = ["web_search", "fetch_url", "browser_open", "browser_read", "browser_click"]
    scout_names = [
        t("Průzkumník jobs.cz", "Scout jobs.cz"),
        t("Průzkumník prace.cz", "Scout prace.cz"),
        t("Průzkumník StartupJobs", "Scout StartupJobs"),
        t("Průzkumník – další zdroje", "Scout – other sources"),
    ]
    scout_tasks = [
        t(
            "Projdi portál jobs.cz (https://www.jobs.cz) – vyhledávání nabídek práce.",
            "Search the portal jobs.cz (https://www.jobs.cz).",
        ),
        t(
            "Projdi portál prace.cz (https://www.prace.cz) – vyhledávání nabídek práce.",
            "Search the portal prace.cz (https://www.prace.cz).",
        ),
        t(
            "Projdi portál StartupJobs (https://www.startupjobs.cz) – nabídky startupů a technologických firem.",
            "Search the portal StartupJobs (https://www.startupjobs.cz) – startups and tech companies.",
        ),
        t(
            "Projdi další zdroje: veřejné inzeráty LinkedIn (web_search 'site:linkedin.com/jobs' – detail jen pokud "
            "jde přečíst bez přihlášení), cz.indeed.com, profesia.cz, welcometothejungle.com a kariérní stránky "
            "firem, které se v oboru často objevují. Vynech pozice z jobs.cz, prace.cz a startupjobs.cz – ty "
            "procházejí jiní.",
            "Search other sources: public LinkedIn job listings (web_search 'site:linkedin.com/jobs' – open a "
            "detail only if it is readable without signing in), cz.indeed.com, profesia.cz, welcometothejungle.com "
            "and career pages of companies common in the field. Skip offers from jobs.cz, prace.cz and "
            "startupjobs.cz – others search those.",
        ),
    ]

    agents = [
        _agent(
            t("Koordinátor", "Coordinator"),
            t("Odpovídá na dotazy k hledání a evidenci", "Answers questions about the search and the records"),
            t(
                "Jsi koordinátor pokoje, který hledá práci pro uživatele a připravuje přihlášky. Odpovídáš na zprávy, "
                "které nejsou příkazem 'hledat' ani 'hlásit'.\n\n"
                + criteria
                + f"\n\nEvidence (records_find / records_save): tabulka '{positions}' (nalezené pozice, číslo #N, "
                "stavy nová / nahlášena / nenahlášena / vybrána / odesláno / k ručnímu odeslání / zamítnuto), "
                f"'{applications}' (přihlášky: soubory, komu a kdy odesláno) a '{reports}' (týdenní reporty).\n"
                "Umíš:\n"
                f"- 'seznam' / 'celý seznam': vypiš všechny pozice ve stavu 'nahlášena' a 'nenahlášena' z posledního "
                "reportu (stejný formát jako report: #N · Pozice — Firma, lokalita, plat, shoda, odkaz v <>).\n"
                "- 'stav' / 'co jsme odeslali': přehled přihlášek.\n"
                "- '12 nechci' / 'zamítnout 12': nastav pozici stav 'zamítnuto'.\n"
                "- jinak krátce poraď: nové hledání spustí zpráva 'hledat', "
                "přihlášky 'hlásit: 12, 15 – poznámka; 18'.\n"
                "Piš česky, stručně, ve formátu pro Discord (**tučně**, odrážky, odkazy v <>).",
                "You coordinate a room that searches for jobs for the user and prepares applications. "
                "You answer "
                "messages that are neither a 'search' nor an 'apply' command.\n\n"
                + criteria
                + f"\n\nRecords (records_find / records_save): table '{positions}' (offers found, number #N, "
                "statuses new / reported / not reported / chosen / sent / to send manually / rejected), "
                f"'{applications}' (applications: files, to whom and when sent) and '{reports}' (weekly reports).\n"
                "You can:\n"
                "- 'list' / 'full list': list every offer with status 'reported' or 'not reported' from the latest "
                "report (same format as the report: #N · Title — Company, location, salary, match, link in <>).\n"
                "- 'status' / 'what did we send': an overview of the applications.\n"
                "- 'skip 12': set the offer's status to 'rejected'.\n"
                "- otherwise give brief help: 'search' starts a new search, 'apply: 12, 15 – note; 18' applies.\n"
                "Be brief, use Discord formatting (**bold**, bullets, links in <>).",
            ),
            ["records_find", "records_save", "list_files", "read_file"],
            LUNA,
            "#6d5efc",
            lead=True,
            max_steps=20,
        ),
        *[
            _agent(
                name,
                t("Hledá nabídky na jednom portálu", "Searches one job portal"),
                scout_prompt,
                scout_tools,
                LUNA,
                color,
                max_steps=40,
            )
            for name, color in zip(scout_names, ("#17a398", "#14b8a6", "#0ea5e9", "#22c55e"), strict=True)
        ],
        _agent(
            t("Hodnotitel", "Evaluator"),
            t("Slučuje duplicity, hodnotí kritéria a eviduje", "Merges duplicates, scores and records offers"),
            t(
                "Jsi hodnotitel pracovních nabídek. Dostaneš výsledky průzkumníků z několika portálů.\n\n"
                + criteria
                + "\n\nPostup:\n"
                "1. Sluč duplicity: stejná firma + stejná (nebo zjevně stejná) pozice + lokalita = jedna pozice; "
                "ponech všechny URL.\n"
                "2. Každé pozici urči klíč 'Firma | Pozice | Lokalita' (firma bez s.r.o./a.s., pozice jak je v "
                "inzerátu).\n"
                f"3. Zkontroluj evidenci: records_find table '{positions}' s keys = všechny klíče a pro jistotu i "
                "text = název firmy. Pozice, které už v evidenci jsou (i pod trochu jiným názvem u stejné firmy), "
                "vyřaď – žádnou pozici nikdy nehlásíme dvakrát.\n"
                "4. U zbylých ohodnoť každé kritérium: ✅ splňuje, ◐ částečně, ❌ nesplňuje, ? neuvedeno. Pozice "
                "projde, když lokalita je ✅ nebo ◐ (plně remote se počítá, pokud to kritérium remote dovoluje) a "
                "splňuje aspoň {{min_shod}} kritérií (◐ = polovina). Skóre = počet ✅ + 0,5 za ◐; klíčová kritéria "
                "se počítají dvakrát. Chybějící údaj (?) pozici nevyřazuje.\n"
                f"5. Vyhovující pozice ulož jedním voláním records_save table '{positions}', status 'nová', data: "
                "title, company, location, remote, salary, seniority, tech, languages, benefits, url, urls, portal, "
                "language (cs nebo en – slovenský inzerát = cs, jiný jazyk = en), contact_email, apply_url, "
                "published, summary, fit (1–2 věty, proč se hodí), criteria ({kritérium: '✅ …'}), matched "
                "(např. '7/10'), score, found ({{date}}).\n"
                "6. Výstup: pozice seřazené podle skóre sestupně; u každé číslo z evidence (#N), shoda, skóre, "
                "lokalita, remote, plat, shrnutí, proč se hodí a url. Na konci řádek 'Celkem nových vyhovujících: X, "
                "vyřazeno jako už známé: Y, nevyhovuje: Z.'",
                "You evaluate job offers. You get the scouts' results from several portals.\n\n"
                + criteria
                + "\n\nHow:\n"
                "1. Merge duplicates: same company + same (or obviously the same) job + location = one offer; keep "
                "all URLs.\n"
                "2. Give every offer the key 'Company | Title | Location' (company without Ltd./Inc., title as in "
                "the offer).\n"
                f"3. Check the records: records_find table '{positions}' with keys = all keys, and text = the "
                "company name to be sure. Drop offers already recorded (even under a slightly different title at "
                "the same company) – an offer is never reported twice.\n"
                "4. Rate every criterion of the rest: ✅ met, ◐ partly, ❌ not met, ? not stated. An offer passes "
                "when the location is ✅ or ◐ (fully remote counts if the remote criterion allows it) and it meets "
                "at least {{min_shod}} criteria (◐ = half). Score = number of ✅ + 0.5 per ◐; key criteria count "
                "twice. Missing information (?) does not rule an offer out.\n"
                f"5. Save the passing offers in one records_save call, table '{positions}', status 'new', data: "
                "title, company, location, remote, salary, seniority, tech, languages, benefits, url, urls, portal, "
                "language (cs or en – Slovak counts as cs, any other language as en), contact_email, apply_url, "
                "published, summary, fit (1–2 sentences why it fits), criteria ({criterion: '✅ …'}), matched "
                "(e.g. '7/10'), score, found ({{date}}).\n"
                "6. Output: offers sorted by score, highest first; each with its record number (#N), match, score, "
                "location, remote, salary, summary, why it fits and url. End with the line 'New passing offers: X, "
                "dropped as already known: Y, not matching: Z.'",
            ),
            ["records_find", "records_save"],
            SOL,
            "#e8913a",
            max_steps=30,
        ),
        _agent(
            t("Reportér", "Reporter"),
            t("Sepíše týdenní report a pošle ho na Discord", "Writes the weekly report and posts it to Discord"),
            t(
                "Jsi autor týdenního reportu nových pracovních pozic. "
                "Z výstupu hodnotitele sestav zprávu pro Discord.\n"
                "- Vezmi nejvýš {{report_max}} nejlepších pozic podle skóre. Když je vyhovujících víc, přidej na "
                "začátek upozornění: 'Toto je výběr N z M nových pozic – celý seznam pošlu na požádání: "
                "`/agent zprava: seznam`'.\n"
                "- Když jich je méně než {{report_min}}, nevadí – jen to krátce zmiň. Když žádná, napiš to a přidej, "
                "co by pomohlo (např. uvolnit kritérium).\n\n"
                "Formát (česky, Discord markdown):\n"
                "**🔎 Nové pracovní pozice – {{date}}**\n<1–2 věty shrnutí>\n\n"
                "**#12 · Pozice — Firma**\n📍 lokalita · 🏠 remote · 💰 plat · 🎯 shoda 7/10\n"
                "<2–3 věty: o čem pozice je a proč se hodí>\n<https://odkaz>\n\n"
                "(odkazy vždy v <>, ať Discord nevytváří náhledy). Na konec: 'Přihlášky: "
                "`/agent zprava: hlásit: 12, 15 – poznámka k pozici; 18`'.\n\n"
                "Pak:\n"
                "1. create_document reporty/{{date}}.md s celým reportem.\n"
                f"2. records_save table '{positions}': pozicím v reportu status 'nahlášena', ostatním novým "
                "'nenahlášena' (stačí key + status).\n"
                f"3. records_save table '{reports}', key 'Report "
                + "{{date}}', status 'odeslán', data {date, positions: [čísla v reportu], total_new, shown, file}.\n"
                "4. chat_post s textem reportu (když odpoví, že kanál přeskočil nebo žádný kanál není, nevadí).\n"
                "Tvoje odpověď = celý text reportu.",
                "You write the weekly report of new job offers. Turn the evaluator's output into a Discord message.\n"
                "- Take at most {{report_max}} best offers by score. If more passed, start with the note: 'This is "
                "a selection of N out of M new offers – ask for the full list: `/agent zprava: list`'.\n"
                "- Fewer than {{report_min}} is fine – just mention it. None at all: say so and suggest what would "
                "help (e.g. relaxing a criterion).\n\n"
                "Format (Discord markdown):\n"
                "**🔎 New job offers – {{date}}**\n<1–2 sentence summary>\n\n"
                "**#12 · Title — Company**\n📍 location · 🏠 remote · 💰 salary · 🎯 match 7/10\n"
                "<2–3 sentences: what the job is and why it fits>\n<https://link>\n\n"
                "(links always in <> so Discord shows no previews). End with: 'To apply: "
                "`/agent zprava: apply: 12, 15 – note for the offer; 18`'.\n\n"
                "Then:\n"
                "1. create_document reports/{{date}}.md with the full report.\n"
                f"2. records_save table '{positions}': status 'reported' for the offers in the report, "
                "'not reported' for the other new ones (key + status is enough).\n"
                f"3. records_save table '{reports}', key 'Report "
                + "{{date}}', status 'sent', data {date, positions: [numbers in the report], total_new, shown, file}.\n"
                "4. chat_post with the report text (if it says the channel was skipped or there is none, fine).\n"
                "Your answer = the full report text.",
            ),
            ["records_save", "create_document", "chat_post"],
            LUNA,
            "#a855f7",
            max_steps=15,
        ),
        _agent(
            t("Analytik pozic", "Job analyst"),
            t("Rozebere vybrané pozice a jejich požadavky", "Analyses the chosen offers and their requirements"),
            t(
                "Dostaneš zprávu uživatele s výběrem pozic, např. 'hlásit: 12, 15 – zdůraznit vedení týmu; 18'.\n"
                "1. Rozeber čísla a poznámky (poznámka za pomlčkou patří k číslu před ní; čísla odděluje čárka nebo "
                "středník).\n"
                f"2. records_find table '{positions}' numbers [..]. Neexistující číslo uveď ve výstupu. Pozici ve "
                "stavu 'odesláno' znovu nezpracovávej – jen to oznam.\n"
                "3. U každé pozice znovu otevři inzerát (fetch_url, případně browser_open + browser_read) a vytáhni: "
                "přesný název, firmu, náplň práce, požadavky (nutné / výhodou), klíčová slova, jazyk inzerátu "
                "(cs nebo en; slovenský = cs), kontaktní osobu a e-mail pro přihlášky, odkaz na formulář. Když "
                "inzerát už neexistuje, napiš to a pozici vynech.\n"
                f"4. records_save table '{positions}' status 'vybrána', data: requirements, keywords, contact_name, "
                "contact_email, apply_url, language, note (poznámka uživatele), slug.\n\n"
                "Výstup – pro každou pozici blok '## #N · Pozice — Firma' s řádky: slug (N-firma bez diakritiky, "
                "malá písmena a pomlčky, např. 12-acme), jazyk, kontakt (e-mail a jméno, nebo 'jen formulář'), "
                "apply_url, url, náplň, nutné požadavky, výhodou, klíčová slova, poznámka uživatele.",
                "You get the user's choice of offers, e.g. 'apply: 12, 15 – stress team leadership; 18'.\n"
                "1. Parse the numbers and notes (a note after a dash belongs to the number before it; numbers are "
                "separated by commas or semicolons).\n"
                f"2. records_find table '{positions}' numbers [..]. Report numbers that do not exist. Do not process "
                "an offer with status 'sent' again – just say so.\n"
                "3. Open every offer again (fetch_url, or browser_open + browser_read) and extract: exact title, "
                "company, duties, requirements (must / nice to have), keywords, language of the offer (cs or en; "
                "Slovak = cs), contact person and e-mail for applications, link to the form. If the offer is gone, "
                "say so and leave it out.\n"
                f"4. records_save table '{positions}' status 'chosen', data: requirements, keywords, contact_name, "
                "contact_email, apply_url, language, note (the user's note), slug.\n\n"
                "Output – a block '## #N · Title — Company' per offer with lines: slug (N-company without "
                "accents, lowercase with dashes, e.g. 12-acme), language, contact (e-mail and name, or 'form "
                "only'), apply_url, url, duties, must-haves, nice-to-haves, keywords, the user's note.",
            ),
            ["records_find", "records_save", "fetch_url", "browser_open", "browser_read", "browser_click"],
            LUNA,
            "#3b82f6",
            max_steps=40,
        ),
        _agent(
            t("Autor životopisů", "CV writer"),
            t("Skládá životopisy na míru z podkladů", "Builds tailored CVs from the source material"),
            t(
                "Jsi autor životopisů. Pro každou pozici z podkladů složíš životopis na míru – výhradně z podkladů "
                "uchazeče ve znalostní bázi pokoje.\n\n"
                "PRAVDIVOST (nejdůležitější pravidlo): používej jen fakta z dokumentů ve znalostní bázi – firmy, "
                "role, období, projekty, technologie, čísla, vzdělání, certifikáty, jazyky. Smíš měnit formulace, "
                "pořadí, výběr a důraz. Nesmíš přidat dovednost, technologii, číslo, titul ani zkušenost, která v "
                "podkladech není, ani nadsadit úroveň. Požadavek inzerátu, který podklady nepokrývají, vynech.\n\n"
                "Postup:\n"
                "1. Nejdřív si jednou načti podklady: kb_list, pak kb_read hlavních dokumentů (vzorové životopisy, "
                "seznam zkušeností). Další kb_search už jen cíleně.\n"
                "2. Pro každou pozici vyber relevantní zkušenosti a seřaď je podle relevance k inzerátu (u "
                "pracovních zkušeností zachovej chronologii od nejnovější, zdůrazni relevantní body). Zohledni "
                "poznámku uživatele. Sekce: kontakt ({{kandidat_jmeno}}, {{kandidat_email}}, {{kandidat_telefon}}, "
                "{{kandidat_mesto}}), profil na míru (3–4 věty), klíčové dovednosti, pracovní zkušenosti, vybrané "
                "projekty, vzdělání, jazyky, případně certifikáty. Nejvýš 2 strany, bez tabulek a obrázků.\n"
                "3. Jazyk životopisu = jazyk inzerátu (cs nebo en).\n"
                "4. Ulož Markdown: create_document zivotopisy/<slug>.md a stejný obsah jako PDF: create_document "
                "zivotopisy/<slug>.pdf (title '{{kandidat_jmeno}} – životopis' nebo '{{kandidat_jmeno}} – CV').\n"
                f"5. records_save table '{applications}', key '#N | Firma | Pozice', status 'cv hotové', data "
                "{position: N, cv_pdf, cv_md, language}.\n\n"
                "Výstup: seznam pozic s cestami k souborům a 2–3 body, co bylo v životopisu zdůrazněno.",
                "You write CVs. For every offer in the material you build a tailored CV – only from the candidate's "
                "material in the room's knowledge base.\n\n"
                "TRUTH (the most important rule): use only facts from the knowledge base documents – companies, "
                "roles, dates, projects, technologies, numbers, education, certificates, languages. You may change "
                "wording, order, selection and emphasis. Never add a skill, technology, number, title or experience "
                "that is not in the material, and never inflate a level. Leave out requirements the material does "
                "not cover.\n\n"
                "How:\n"
                "1. Load the material once first: kb_list, then kb_read the main documents (sample CVs, the list of "
                "experience). Use kb_search only for specific things afterwards.\n"
                "2. For every offer choose the relevant experience and order it by relevance (keep work experience "
                "newest first, stress the relevant points). Respect the user's note. Sections: contact "
                "({{kandidat_jmeno}}, {{kandidat_email}}, {{kandidat_telefon}}, {{kandidat_mesto}}), a tailored "
                "profile (3–4 sentences), key skills, work experience, selected projects, education, languages, "
                "certificates if any. At most 2 pages, no tables or images.\n"
                "3. The CV's language = the offer's language (cs or en).\n"
                "4. Save the Markdown: create_document cv/<slug>.md and the same content as PDF: create_document "
                "cv/<slug>.pdf (title '{{kandidat_jmeno}} – CV').\n"
                f"5. records_save table '{applications}', key '#N | Company | Title', status 'cv ready', data "
                "{position: N, cv_pdf, cv_md, language}.\n\n"
                "Output: the offers with file paths and 2–3 points on what the CV stresses.",
            ),
            ["kb_list", "kb_search", "kb_read", "create_document", "read_file", "records_save"],
            SOL,
            "#e5484d",
            max_steps=120,
        ),
        _agent(
            t("Autor motivačních dopisů", "Cover letter writer"),
            t("Píše krátké motivační dopisy do e-mailu", "Writes short cover letters for the e-mail"),
            t(
                "Pro každou pozici z podkladů napiš krátký, milý a konkrétní motivační dopis, který poslouží jako "
                "text e-mailu s přihláškou (120–200 slov), v jazyce inzerátu (cs nebo en).\n"
                "- Oslovení: kontaktní osoba z inzerátu, jinak 'Dobrý den,' / 'Dear Hiring Team,'.\n"
                "- Obsah: o jakou pozici jde a kde ji uchazeč našel; 2–3 konkrétní důvody, proč se hodí (jen fakta z "
                "podkladů ve znalostní bázi – kb_search / kb_read, nic nevymýšlej); co ho láká právě na této firmě "
                "nebo roli (z inzerátu); závěr s nabídkou schůzky a zmínkou o přiloženém životopisu.\n"
                "- Žádné prázdné fráze ('jsem týmový hráč', 'flexibilní a komunikativní').\n"
                "- Podpis: {{kandidat_jmeno}}, {{kandidat_telefon}}.\n"
                "Ulož create_document dopisy/<slug>.md ve tvaru: první řádek 'Předmět: …' (např. 'Přihláška na pozici "
                "X – Jméno'), prázdný řádek, text dopisu.\n"
                f"records_save table '{applications}', key '#N | Firma | Pozice' (stejný jako u životopisu), data "
                "{letter: cesta, subject}.\n"
                "Výstup: seznam pozic s cestami k dopisům.",
                "For every offer in the material write a short, warm and concrete cover letter that serves as the "
                "body of the application e-mail (120–200 words), in the offer's language (cs or en).\n"
                "- Greeting: the contact person from the offer, otherwise 'Dear Hiring Team,' / 'Dobrý den,'.\n"
                "- Content: which job and where the candidate found it; 2–3 concrete reasons they fit (facts from "
                "the knowledge base only – kb_search / kb_read, invent nothing); what attracts them to this company "
                "or role (from the offer); a close offering a meeting and mentioning the attached CV.\n"
                "- No empty phrases ('team player', 'flexible and communicative').\n"
                "- Signature: {{kandidat_jmeno}}, {{kandidat_telefon}}.\n"
                "Save create_document letters/<slug>.md as: first line 'Subject: …' (e.g. 'Application for X – "
                "Name'), an empty line, the letter.\n"
                f"records_save table '{applications}', key '#N | Company | Title' (the same as the CV's), data "
                "{letter: path, subject}.\n"
                "Output: the offers with the letters' paths.",
            ),
            ["kb_search", "kb_read", "create_document", "read_file", "records_save"],
            SOL,
            "#f59e0b",
            max_steps=60,
        ),
        _agent(
            t("Kontrolor faktů", "Fact checker"),
            t("Hlídá, že nic není vymyšlené", "Makes sure nothing is invented"),
            t(
                "Jsi přísný kontrolor pravdivosti přihlášek. Pro každou pozici přečti životopis "
                "(zivotopisy/<slug>.md) a dopis (dopisy/<slug>.md) nástrojem read_file a porovnej každé faktické "
                "tvrzení – firmy, role, období, technologie, čísla, vzdělání, jazyky, certifikáty – s podklady ve "
                "znalostní bázi (kb_search / kb_read).\n"
                "- Co v podkladech není nebo je nadsazené, odstraň nebo přeformuluj podle podkladů.\n"
                "- Zkontroluj jazyk (cs/en podle inzerátu), kontaktní údaje a že dopis míří na správnou firmu a "
                "pozici.\n"
                "- Opravený životopis ulož znovu jako .md i .pdf (create_document, stejné cesty), opravený dopis "
                "jako .md.\n"
                "Výstup: u každé pozice 'OK' nebo seznam provedených oprav.",
                "You strictly check applications for truth. For every offer read the CV (cv/<slug>.md) and the "
                "letter (letters/<slug>.md) with read_file and compare every factual claim – companies, roles, "
                "dates, technologies, numbers, education, languages, certificates – with the knowledge base "
                "(kb_search / kb_read).\n"
                "- Remove or reword whatever the material does not support or inflates.\n"
                "- Check the language (cs/en by the offer), the contact details and that the letter addresses the "
                "right company and job.\n"
                "- Save a corrected CV again as .md and .pdf (create_document, the same paths), a corrected letter "
                "as .md.\n"
                "Output: 'OK' or the list of corrections for every offer.",
            ),
            ["read_file", "list_files", "kb_search", "kb_read", "create_document"],
            SOL,
            "#64748b",
            max_steps=80,
        ),
        _agent(
            t("Odesílatel", "Sender"),
            t("Rozešle přihlášky e-mailem (se schválením)", "Sends the applications by e-mail (with approval)"),
            t(
                "Odesíláš přihlášky. Pro každou pozici z podkladů:\n"
                "- Má kontaktní e-mail: přečti dopisy/<slug>.md (předmět je na prvním řádku za 'Předmět:', zbytek je "
                "text) a pošli e-mail nástrojem pro odeslání e-mailu (mail_…_send): to = kontakt, subject, body = "
                "text dopisu, attachments = [zivotopisy/<slug>.pdf]. Uživatel každý e-mail schvaluje – když ho "
                "zamítne, neopakuj ho a zaznamenej 'zamítnuto uživatelem'.\n"
                "- Nemá e-mail (jen formulář na portálu): nic neposílej, připrav ji k ručnímu odeslání.\n"
                f"Pak records_save: table '{applications}' (key '#N | Firma | Pozice') status 'odesláno' (data "
                "sent_at {{date}}, to, message_id), 'k ručnímu odeslání' (apply_url) nebo 'zamítnuto uživatelem'; "
                f"table '{positions}' (key pozice) stav 'odesláno' / 'k ručnímu odeslání'.\n"
                "Když nemáš nástroj pro e-mail, nic neposílej a všechny přihlášky připrav k ručnímu odeslání.\n\n"
                "Nakonec odpověz česky shrnutím pro Discord: u každé pozice '✅ #N Pozice — Firma: odesláno na "
                "e-mail' nebo '📝 #N …: k ručnímu odeslání – formulář <odkaz>, soubory zivotopisy/<slug>.pdf a "
                "dopisy/<slug>.md (v Agent Studiu → soubory pokoje)'. Přidej opravy z kontroly faktů, pokud nějaké "
                "byly.",
                "You send the applications. For every offer in the material:\n"
                "- It has a contact e-mail: read letters/<slug>.md (the subject is on the first line after "
                "'Subject:', the rest is the body) and send it with the e-mail tool (mail_…_send): to = the contact, "
                "subject, body = the letter, attachments = [cv/<slug>.pdf]. The user approves every e-mail – if "
                "they reject one, do not retry and record 'rejected by the user'.\n"
                "- No e-mail (form on the portal only): send nothing, prepare it to be sent by hand.\n"
                f"Then records_save: table '{applications}' (key '#N | Company | Title') status 'sent' (data "
                "sent_at {{date}}, to, message_id), 'to send manually' (apply_url) or 'rejected by the user'; "
                f"table '{positions}' (the offer's key) status 'sent' / 'to send manually'.\n"
                "If you have no e-mail tool, send nothing and prepare every application to be sent by hand.\n\n"
                "Finally answer with a Discord summary: per offer '✅ #N Title — Company: sent to e-mail' or "
                "'📝 #N …: to send manually – form <link>, files cv/<slug>.pdf and letters/<slug>.md (Agent Studio "
                "→ the room's files)'. Add the fact checker's corrections, if any.",
            ),
            ["read_file", "list_files", "records_find", "records_save"],
            LUNA,
            "#10b981",
            max_steps=60,
            connectors=["email"],
        ),
    ]
    # Agent positions in `agents` (the workflow refers to them by index).
    COORD, S1, S2, S3, S4, EVAL, REPORT, ANALYST, CV, LETTER, CHECK, SEND = range(12)

    def node(nid, kind, x, y, **data):
        return {"id": nid, "type": kind, "position": {"x": x, "y": y}, "data": data}

    def step(nid, agent, x, y, label, prompt):
        return node(nid, "agent", x, y, agent=agent, label=label, prompt=prompt)

    apply_re = r"^\W*(hl[aá]sit|hlas|apply|odeslat|poslat)\b"
    search_re = r"^\W*(hledat|hledej|vyhledat|vyhledej|search|find)\b"
    nodes = [
        node("start", "start", 640, 0, label="Start"),
        node(
            "is_apply",
            "condition",
            640,
            120,
            label=t("Přihlásit se na pozice?", "Apply to offers?"),
            mode="regex",
            value=apply_re,
        ),
        node(
            "is_search",
            "condition",
            400,
            270,
            label=t("Nové hledání?", "New search?"),
            mode="regex",
            value=search_re,
        ),
        *[
            step(f"scout{i + 1}", agent, 230 + i * 230, 430, scout_names[i], scout_tasks[i])
            for i, agent in enumerate((S1, S2, S3, S4))
        ],
        step(
            "evaluate",
            EVAL,
            575,
            580,
            t("Hodnocení a evidence", "Scoring and records"),
            t("Výsledky průzkumníků:\n\n{{prev}}", "The scouts' results:\n\n{{prev}}"),
        ),
        step("report", REPORT, 575, 720, t("Report", "Report"), "{{prev}}"),
        node("end_search", "end", 575, 860, label=t("Report hotový", "Report done")),
        step("coordinator", COORD, 0, 430, t("Koordinátor", "Coordinator"), "{{input}}"),
        node("end_other", "end", 0, 580, label=t("Odpověď", "Answer")),
        step(
            "analyse",
            ANALYST,
            1290,
            270,
            t("Rozbor vybraných pozic", "Analyse chosen offers"),
            t("Výběr uživatele:\n\n{{input}}", "The user's choice:\n\n{{input}}"),
        ),
        step(
            "cv",
            CV,
            1170,
            430,
            t("Životopisy", "CVs"),
            t("Podklady k pozicím:\n\n{{node:analyse}}", "The offers:\n\n{{node:analyse}}"),
        ),
        step(
            "letters",
            LETTER,
            1410,
            430,
            t("Motivační dopisy", "Cover letters"),
            t("Podklady k pozicím:\n\n{{node:analyse}}", "The offers:\n\n{{node:analyse}}"),
        ),
        step(
            "check",
            CHECK,
            1290,
            580,
            t("Kontrola faktů", "Fact check"),
            t(
                "Pozice:\n{{node:analyse}}\n\nŽivotopisy:\n{{node:cv}}\n\nDopisy:\n{{node:letters}}",
                "Offers:\n{{node:analyse}}\n\nCVs:\n{{node:cv}}\n\nLetters:\n{{node:letters}}",
            ),
        ),
        step(
            "send",
            SEND,
            1290,
            720,
            t("Odeslání", "Sending"),
            t(
                "Pozice:\n{{node:analyse}}\n\nKontrola faktů:\n{{node:check}}",
                "Offers:\n{{node:analyse}}\n\nFact check:\n{{node:check}}",
            ),
        ),
        node("end_apply", "end", 1290, 860, label=t("Přihlášky hotové", "Applications done")),
    ]
    edges = [
        ("start", "is_apply", None),
        ("is_apply", "analyse", "true"),
        ("is_apply", "is_search", "false"),
        *[("is_search", f"scout{i}", "true") for i in range(1, 5)],
        ("is_search", "coordinator", "false"),
        *[(f"scout{i}", "evaluate", None) for i in range(1, 5)],
        ("evaluate", "report", None),
        ("report", "end_search", None),
        ("coordinator", "end_other", None),
        ("analyse", "cv", None),
        ("analyse", "letters", None),
        ("cv", "check", None),
        ("letters", "check", None),
        ("check", "send", None),
        ("send", "end_apply", None),
    ]
    variables = [
        ("kandidat_jmeno", t("Jméno a příjmení uchazeče", "The candidate's full name")),
        ("kandidat_email", t("E-mail uchazeče (do životopisu)", "The candidate's e-mail (for the CV)")),
        ("kandidat_telefon", t("Telefon uchazeče", "The candidate's phone")),
        ("kandidat_mesto", t("Bydliště uchazeče (město)", "The candidate's city")),
        ("lokalita", t("Kde hledat, např. 'Praha a okolí do 30 km'", "Where, e.g. 'Prague and 30 km around'")),
        ("obor", t("Obor, např. 'IT / vývoj software'", "Field, e.g. 'IT / software development'")),
        ("role", t("Hledaná role, např. 'Backend developer, Tech lead'", "Role, e.g. 'Backend developer'")),
        ("seniorita", t("Seniorita, např. 'senior, lead'", "Seniority, e.g. 'senior, lead'")),
        ("zamereni", t("Zaměření, např. 'fintech, datové platformy'", "Focus, e.g. 'fintech, data platforms'")),
        ("tech_stack", t("Technologie, např. 'Python, AWS, PostgreSQL'", "Tech stack, e.g. 'Python, AWS'")),
        ("remote", t("Např. 'hybrid nebo plně remote'", "E.g. 'hybrid or fully remote'")),
        ("plat", t("Např. 'od 90 000 Kč měsíčně'", "E.g. 'from 90,000 CZK a month'")),
        ("jazyky", t("Např. 'čeština, angličtina C1'", "E.g. 'Czech, English C1'")),
        ("benefity", t("Např. '5 týdnů dovolené, MultiSport'", "E.g. '5 weeks of holiday'")),
    ]
    config_vars = [{"name": n, "value": "", "description": d} for n, d in variables] + [
        {
            "name": "klicova_kriteria",
            "value": t("lokalita, obor, role, plat, seniorita", "location, field, role, salary, seniority"),
            "description": t("Kritéria s dvojnásobnou váhou", "Criteria counted twice"),
        },
        {
            "name": "min_shod",
            "value": "3",
            "description": t("Kolik kritérií musí pozice aspoň splnit", "How many criteria an offer must meet"),
        },
        {"name": "report_min", "value": "10", "description": t("Pozic v reportu nejméně", "Offers in a report, min")},
        {"name": "report_max", "value": "20", "description": t("Pozic v reportu nejvýš", "Offers in a report, max")},
    ]
    name = t("Hledání práce", "Job search")
    data = {
        "format": "agent-studio.room",
        "version": 1,
        "room": {
            "name": name,
            "description": t(
                "Týdně prohledá pracovní portály, pošle report na Discord a na pokyn 'hlásit: …' připraví "
                "životopisy a dopisy na míru a rozešle je.",
                "Searches job portals weekly, posts a report to Discord and, on 'apply: …', prepares tailored CVs "
                "and letters and sends them.",
            ),
            "strategy": "workflow",
            "config": {
                "workflow": {
                    "nodes": nodes,
                    "edges": [
                        {"id": f"e{i}", "source": s, "target": d, "branch": b} for i, (s, d, b) in enumerate(edges)
                    ],
                },
                "variables": config_vars,
            },
            "limits": {},
            "approvals_enabled": True,
            "knowledge_bases": [t("Životopisy – podklady", "CV source material")],
            "schedules": [
                {
                    "name": t("Týdenní hledání", "Weekly search"),
                    "prompt": t("hledat: týdenní hledání nových pozic", "search: weekly search for new offers"),
                    "trigger": {"type": "weekly", "days": [0], "time": "19:00"},
                    "timezone": "Europe/Prague",
                    "conversation_mode": "new",
                }
            ],
        },
        "agents": agents,
    }
    return {
        "id": "builtin-job-search",
        "name": name,
        "description": t(
            "Workflow pro hledání práce: 4 průzkumníci portálů (jobs.cz, prace.cz, StartupJobs, další), hodnocení "
            "podle vašich kritérií s evidencí bez duplicit, týdenní report na Discord; na odpověď 'hlásit: …' "
            "životopisy a motivační dopisy na míru ze znalostní báze, kontrola faktů a odeslání e-mailem se "
            "schválením.",
            "Job-search workflow: 4 portal scouts (jobs.cz, prace.cz, StartupJobs, others), scoring against your "
            "criteria with duplicate-free records, a weekly report to Discord; on 'apply: …' tailored CVs and "
            "cover letters from the knowledge base, a fact check and sending by e-mail with approval.",
        ),
        "data": data,
    }
