"""Web atlas tools: the explorer records websites, the script builder writes and tests scripts, the repairer fixes
them (atlas.py). The browser itself is driven through the Playwright MCP server attached to the same shared browser.
"""

import json
from typing import Any

from .. import atlas
from ..config import get_settings
from ..db import SessionLocal
from ..plugins import register_tool
from .base import Tool, ToolContext, ToolError, truncate


def _guard(fn):
    async def wrapper(self, args, ctx):
        try:
            return await fn(self, args, ctx)
        except atlas.AtlasError as exc:
            raise ToolError(str(exc)) from exc

    return wrapper


@register_tool
class AtlasSiteTool(Tool):
    name = "atlas_site"
    description = (
        "What the web atlas knows: without `domain` the list of sites and their tasks; with `domain` the saved pages, "
        "elements (with verified locators, sensitive ones marked) and tasks of that site. Check it before exploring – "
        "never explore again what is already known and fresh."
    )
    label = {"cs": "Atlas webů: co víme o webu", "en": "Web atlas: what we know"}
    parameters = {"type": "object", "properties": {"domain": {"type": "string", "description": "e.g. obchod.example"}}}

    @_guard
    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        with SessionLocal() as db:
            return truncate(
                atlas.describe_site(db, args["domain"]) if args.get("domain") else atlas.list_all(db), 30000
            )


@register_tool
class AtlasCapturePage(Tool):
    name = "atlas_capture_page"
    description = (
        "Save the page currently open in the shared browser into the atlas (accessibility snapshot + screenshot). "
        "Call it once for every KIND of page that matters for the task (home, search results, product detail, cart …), "
        "not for every product. `url_pattern` describes the address with placeholders, e.g. "
        "https://www.obchod.example/search?q={dotaz}."
    )
    label = {"cs": "Atlas webů: uložit stránku", "en": "Web atlas: save page"}
    parameters = {
        "type": "object",
        "properties": {
            "domain": {"type": "string"},
            "key": {"type": "string", "description": "short id: lowercase, digits, dashes – e.g. search-results"},
            "page_type": {
                "type": "string",
                "description": "home | search | list | detail | cart | checkout | login | other",
            },
            "url_pattern": {"type": "string"},
            "purpose": {"type": "string", "description": "Czech: what the page is for in the task"},
            "url_contains": {
                "type": "string",
                "description": "part of the address of the tab to save (if several are open)",
            },
        },
        "required": ["domain", "key", "page_type", "url_pattern", "purpose"],
    }

    @_guard
    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        return await atlas.capture_page(
            args["domain"],
            args["key"],
            args["page_type"],
            args["url_pattern"],
            args["purpose"],
            args.get("url_contains") or "",
        )


@register_tool
class AtlasSaveElements(Tool):
    name = "atlas_save_elements"
    description = (
        "Save the elements of a saved page that a script needs (search box, buttons, result list, price …). "
        "For each give "
        '2–4 locators in Playwright selector syntax, most stable first: `role=button[name="Hledat"]`, '
        "`[data-testid=search]`, `input[name=q]`, `text=Do košíku`. Each locator is checked live in the shared "
        "browser; "
        "only working ones are stored. For a LIST of results save the item (a locator matching every item, "
        "e.g. `.product-card`) and then each field of an item (name, price, availability, link) with "
        "`within` = the item key "
        "and locators relative to the item (e.g. `a.name`, `.price`); they are checked inside the first item. "
        "Mark `sensitive` for anything a person must do: login (passwords), captcha, "
        "payment (card details) or order (the final 'Objednat / Zaplatit / Odeslat objednávku' button)."
    )
    label = {"cs": "Atlas webů: uložit prvky stránky", "en": "Web atlas: save page elements"}
    parameters = {
        "type": "object",
        "properties": {
            "domain": {"type": "string"},
            "page_key": {"type": "string"},
            "url_contains": {"type": "string"},
            "elements": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "key": {"type": "string"},
                        "purpose": {"type": "string"},
                        "role": {"type": "string"},
                        "name": {"type": "string"},
                        "locators": {"type": "array", "items": {"type": "string"}},
                        "within": {
                            "type": "string",
                            "description": "key of the list item it is inside (e.g. product-item); its locators are "
                            "then relative to that item (e.g. a.name, .price)",
                        },
                        "sensitive": {"type": "string", "enum": ["", "login", "captcha", "payment", "order"]},
                    },
                    "required": ["key", "purpose", "locators"],
                },
            },
        },
        "required": ["domain", "page_key", "elements"],
    }

    @_guard
    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        return await atlas.save_elements(
            args["domain"], args["page_key"], args["elements"], args.get("url_contains") or ""
        )


@register_tool
class AtlasInspect(Tool):
    name = "atlas_inspect"
    description = (
        "Show the real HTML (tags with class, id, data-testid, name, role, aria-label, href – no scripts) of the first "
        "element matching a Playwright locator on the page open in the shared browser, and how many elements match. "
        "The browser snapshot shows only roles and texts, so use this to find stable CSS locators, e.g. of a product "
        "card: `role=link[name=/kabel/i] >> nth=0 >> xpath=ancestor::div[contains(@class,'box')][1]` or simply `.box`."
    )
    label = {"cs": "Atlas webů: HTML prvku", "en": "Web atlas: element HTML"}
    parameters = {
        "type": "object",
        "properties": {
            "locator": {"type": "string"},
            "url_contains": {"type": "string"},
            "depth": {"type": "integer", "description": "levels of children to show (default 6, max 10)"},
        },
        "required": ["locator"],
    }

    @_guard
    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        return truncate(
            await atlas.inspect(args["locator"], args.get("url_contains") or "", int(args.get("depth") or 6)), 12000
        )


@register_tool
class AtlasHandoff(Tool):
    name = "atlas_handoff"
    description = (
        "Hand the shared browser to Jan for something only a person may do: log in, solve a CAPTCHA / bot check, enter "
        "payment details or confirm an order. Leave the page open at that point. Jan gets the noVNC link in the chat; "
        "the run waits for his answer. Never type passwords or card numbers yourself and never press the final "
        "order button."
    )
    label = {"cs": "Atlas webů: předat prohlížeč člověku", "en": "Web atlas: hand over to a person"}
    parameters = {
        "type": "object",
        "properties": {
            "domain": {"type": "string"},
            "kind": {"type": "string", "enum": ["login", "captcha", "payment", "order", "other"]},
            "message": {"type": "string", "description": "Czech: what exactly Jan should do"},
        },
        "required": ["domain", "kind", "message"],
    }

    @_guard
    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        view = get_settings().browser_view_url or "(adresa prohlížeče není nastavená)"
        domain = atlas.domain_of(args["domain"])
        text = f"🙋 **{domain}** – potřebuju tě ({args['kind']}): {args['message']}\nOtevři prohlížeč: {view}"
        await atlas.post_to_room(ctx.room_id, text)
        if args["kind"] == "login":
            with SessionLocal() as db:
                atlas.site(db, domain, create=True).needs_login = True
                db.commit()
        if ctx.ask is None:
            return "Nikdo teď nemůže odpovědět – úkol zastav a napiš, co je potřeba udělat."
        answer = await ctx.ask(f"{args['message']}\nProhlížeč: {view}", ["Hotovo", "Nejde to"])
        return f"Jan odpověděl: {answer}. Zkontroluj stránku (snapshot) a pokračuj."


@register_tool
class AtlasTaskSave(Tool):
    name = "atlas_task_save"
    description = (
        "Create or update a task of a site: what it should do (Czech), its parameters ({name: description}), default "
        "parameter values, the steps learned while exploring ([{action, page, element, value, note}] using atlas keys) "
        'and optionally a schedule: {"type": "daily", "time": "08:00"} | {"type": "weekly", "days": [0], '
        '"time": "08:00"} | {"type": "interval", "minutes": 60} | {} for only on request.'
    )
    label = {"cs": "Atlas webů: uložit úkol", "en": "Web atlas: save task"}
    parameters = {
        "type": "object",
        "properties": {
            "key": {"type": "string"},
            "domain": {"type": "string"},
            "description": {"type": "string"},
            "params": {"type": "object"},
            "default_params": {"type": "object"},
            "steps": {"type": "array", "items": {"type": "object"}},
            "schedule": {"type": "object"},
        },
        "required": ["key", "domain", "description"],
    }

    @_guard
    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        with SessionLocal() as db:
            t = atlas.save_task(
                db,
                key=args["key"],
                domain=args["domain"],
                description=args["description"],
                params=args.get("params") or {},
                default_params=args.get("default_params") or {},
                steps=args.get("steps") or [],
                trigger=args.get("schedule"),
                room_id=ctx.room_id,
                user_id=ctx.user_id,
            )
            db.commit()
            when = f", další běh {t.next_run_at:%d. %m. %H:%M} UTC" if t.next_run_at else ", jen na požádání"
            return f"Úkol `{t.key}` uložen ({len(t.steps)} kroků{when})."


@register_tool
class AtlasScriptSave(Tool):
    name = "atlas_script_save"
    description = (
        "Save a new version of a task's script (not deployed until it passes atlas_script_test and "
        "atlas_script_activate). "
        "The script is a plain JavaScript ES module (not TypeScript) run in the shared browser:\n"
        "export default async function ({ page, params, step, pick, pickAll, text, href, human, log }) {\n"
        "  await step('otevřít web', () => page.goto('https://…'));\n"
        "  const box = await step('najít hledání', () => pick('role=combobox[name=/hledat/i]', 'input[name=q]'));\n"
        "  await step('vyhledat', async () => { await box.fill(params.dotaz); await box.press('Enter'); });\n"
        "  const items = await step('výsledky', () => pickAll('[data-testid=item]', '.box'));  // a Locator of all\n"
        "  const rows = [];\n"
        "  for (const it of (await items.all()).slice(0, 5)) {\n"
        "    rows.push({ name: await text(it, 'a.name', '.title'), price: await text(it, '.price'),\n"
        "                link: await href(it, 'a.name') });  // fields `within` the item: text()/href() try each\n"
        "  }\n"
        "  return { message: 'Czech summary for the chat', data: rows };\n}\n"
        "Rules: every locator argument is ONE Playwright selector string (never join selectors with commas, never "
        "pass objects); pick(...) returns the first visible element of the first selector that matches, pickAll(...) "
        "waits for the first selector that matches anything and returns a Locator of ALL its matches – give them ALL "
        "locators stored in the atlas, most stable first. Wrap every action in step('czech name', …); wait for results "
        "instead of fixed sleeps; for login / captcha / payment / order call `human(kind, 'co má Jan udělat')` – never "
        "type passwords or card numbers, never press the final order button; return {message, data}."
    )
    label = {"cs": "Atlas webů: uložit skript", "en": "Web atlas: save script"}
    parameters = {
        "type": "object",
        "properties": {"task": {"type": "string"}, "code": {"type": "string"}, "note": {"type": "string"}},
        "required": ["task", "code"],
    }

    @_guard
    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        with SessionLocal() as db:
            v = atlas.save_script(db, args["task"], args["code"], args.get("note") or "", ctx.agent_name)
            db.commit()
            return f"Uložena verze {v.version} skriptu `{args['task']}`. Teď ji otestuj (atlas_script_test)."


def _run_text(run) -> str:
    out = {
        "stav": run.status,
        "verze": run.version,
        "trvání_ms": run.duration_ms,
        "krok": run.step,
        "chyba": run.error or None,
        "adresa": run.url or None,
        "průběh": run.logs[-20:],
        "výsledek": run.result,
    }
    return json.dumps({k: v for k, v in out.items() if v not in (None, "", [])}, ensure_ascii=False, indent=1)


@register_tool
class AtlasScriptTest(Tool):
    name = "atlas_script_test"
    description = (
        "Run a script version (default: the newest) in the shared browser 3 times in a row (all must pass – a flaky "
        "script is not deployable) with test parameters and return the result, "
        "or the failing step, error and page state. A version that passes can be deployed with atlas_script_activate."
    )
    label = {"cs": "Atlas webů: otestovat skript", "en": "Web atlas: test script"}
    parameters = {
        "type": "object",
        "properties": {
            "task": {"type": "string"},
            "version": {"type": "integer"},
            "params": {"type": "object"},
            "repeat": {"type": "integer", "description": "runs in a row that must all pass (1–3, default 3)"},
        },
        "required": ["task"],
    }

    @_guard
    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        with SessionLocal() as db:
            t = atlas.task(db, args["task"])
            version = args.get("version") or atlas.version_row(db, t, None).version
        repeat = max(1, min(int(args.get("repeat") or 3), 3))
        runs = []
        for _ in range(repeat):  # a script must work every time, not once by luck
            run = await atlas.execute(args["task"], "test", args.get("params") or {}, version=version)
            runs.append(run)
            if run.status in ("failed", "error"):
                break
        passed = sum(1 for r in runs if r.status in ("ok", "needs_human"))
        with SessionLocal() as db:
            t = atlas.task(db, args["task"])
            atlas.version_row(db, t, version).test_ok = passed == repeat
            db.commit()
        text = f"Prošlo {passed} z {repeat} spuštění.\n" + _run_text(run)
        if run.status in ("failed", "error"):
            # A failed test is a tool error on purpose: repeated failures switch the agent to the stronger model.
            text += "\n\nStránka v okamžiku chyby (zkráceno):\n" + atlas.read_text(run.snapshot_path)[:5000]
            raise ToolError("Test skriptu selhal – oprav skript a ulož novou verzi.\n" + truncate(text, 15000))
        return truncate(text, 15000)


@register_tool
class AtlasScriptActivate(Tool):
    name = "atlas_script_activate"
    description = "Deploy a tested script version as the task's active script (it then runs on schedule / on request)."
    label = {"cs": "Atlas webů: nasadit skript", "en": "Web atlas: deploy script"}
    parameters = {
        "type": "object",
        "properties": {"task": {"type": "string"}, "version": {"type": "integer"}},
        "required": ["task", "version"],
    }

    @_guard
    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        with SessionLocal() as db:
            t = atlas.activate(db, args["task"], int(args["version"]))
            db.commit()
            return f"Nasazena verze {t.active_version} úkolu `{t.key}`."


@register_tool
class AtlasTaskRun(Tool):
    name = "atlas_task_run"
    description = (
        "Run a task's active script now with the given parameters (e.g. when Jan asks in the chat) and return "
        "the result. "
        "No AI model is used by the script itself."
    )
    label = {"cs": "Atlas webů: spustit úkol", "en": "Web atlas: run task"}
    parameters = {
        "type": "object",
        "properties": {"task": {"type": "string"}, "params": {"type": "object"}},
        "required": ["task"],
    }

    @_guard
    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        run = await atlas.execute(args["task"], "manual", args.get("params") or {})
        with SessionLocal() as db:
            t = atlas.task(db, args["task"])
            formatted = atlas.format_result(t.key, t.description, run)
        return truncate(formatted + "\n\n" + _run_text(run), 15000)


@register_tool
class AtlasFailure(Tool):
    name = "atlas_failure"
    description = (
        "For repairing: the last failed run of a task – failing step, error, log, what changed on the page "
        "compared with "
        "the atlas (diff of the accessibility tree), the page at the moment of failure and the script."
    )
    label = {"cs": "Atlas webů: rozbor chyby", "en": "Web atlas: failure report"}
    parameters = {"type": "object", "properties": {"task": {"type": "string"}}, "required": ["task"]}

    @_guard
    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        with SessionLocal() as db:
            return truncate(atlas.failure_report(db, args["task"]), 30000)
