"""Rooms as portable JSON: export/import, saved templates and built-in team templates.

The format never contains secrets or local ids: API keys are left out, knowledge bases and MCP servers
are referenced by name and re-linked on import when a match exists; the quality loop's critic and the
agents of workflow steps are referenced by their position in the list of agents.
"""

import json
import re
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .db import fold
from .models import Agent, Connector, CustomTool, KnowledgeBase, McpServer, PromptCategory, PromptSnippet, Room, Skill
from .names import check_room_capacity, unique_name
from .plugins import PROVIDERS, STRATEGIES, TOOLS
from .team import default_model
from .templates_business import business_templates
from .templates_job_search import job_search_template

FORMAT = "agent-studio.room"
VERSION = 1
AGENT_FIELDS = ("name", "description", "system_prompt", "provider", "model", "params", "tools", "max_steps", "color")


class ImportError_(ValueError):
    pass


# --- export -------------------------------------------------------------------------------


def export_room(db: Session, room: Room) -> dict[str, Any]:
    refs = {a.id: i for i, a in enumerate(room.agents)}
    servers = {s.id: s.name for s in db.scalars(select(McpServer))}
    connectors = {c.id: c.name for c in db.scalars(select(Connector))}
    cats = {c.id: c.name for c in db.scalars(select(PromptCategory))}
    snips = {s.id: s for s in db.scalars(select(PromptSnippet))}
    skill_names = {s.id: s.name for s in db.scalars(select(Skill))}
    custom = {t.id: t.name for t in db.scalars(select(CustomTool))}
    agents = []
    for a in room.agents:
        item = {f: getattr(a, f) for f in AGENT_FIELDS}
        # Custom tools travel by name (their ids belong to this building).
        item["tools"] = [
            {**t, "name": f"custom:{custom[t['name'][7:]]}"} if t.get("name", "").startswith("custom:") else t
            for t in a.tools or []
            if not t.get("name", "").startswith("custom:") or t["name"][7:] in custom
        ]
        item["lead"] = a.id == room.lead_agent_id
        # Extra models travel without their API keys.
        item["routing"] = {
            role: {k: v for k, v in spec.items() if k != "credential_id"}
            for role, spec in (a.routing or {}).items()
            if spec
        }
        item["mcp"] = [
            {"server": servers[m["server_id"]], "tools": m.get("tools")}
            for m in a.mcp or []
            if m.get("server_id") in servers
        ]
        item["connectors"] = [
            {"connector": connectors[c["connector_id"]], "tools": c.get("tools")}
            for c in a.connectors or []
            if c.get("connector_id") in connectors
        ]
        # Prompt library by name (the library of another building may have different ids).
        item["prompt_categories"] = [cats[c] for c in a.prompt_categories or [] if c in cats]
        item["prompts"] = [
            {"category": cats.get(snips[sid].category_id, ""), "prompt": snips[sid].name}
            for sid in a.prompts or []
            if sid in snips
        ]
        # Skills by name too; built-in ones are added again on import.
        item["skills"] = [skill_names[s] for s in a.skills or [] if s in skill_names]
        agents.append(item)
    config = json.loads(json.dumps(room.config or {}))
    config.pop("approval_rules", None)  # trust given to tools of this room, not part of a template
    if config.get("skills"):
        config["skills"] = [skill_names[s] for s in config["skills"] if s in skill_names]
    review = config.get("review")
    if isinstance(review, dict):
        review["critic"] = refs.get(review.pop("critic_agent_id", None))
    # Workflow steps point to agents by their position in the export (ids belong to this room).
    for node in (config.get("workflow") or {}).get("nodes") or []:
        step = node.get("data") or {}
        if "agent_id" in step:
            step["agent"] = refs.get(step.pop("agent_id"))
    kbs = [kb.name for kb in db.scalars(select(KnowledgeBase).where(KnowledgeBase.id.in_(room.kb_ids or [])))]
    return {
        "format": FORMAT,
        "version": VERSION,
        "exported_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "room": {
            "name": room.name,
            "description": room.description,
            "strategy": room.strategy,
            "config": config,
            "limits": room.limits or {},
            "approvals_enabled": room.approvals_enabled,
            "knowledge_bases": kbs,
        },
        "agents": agents,
    }


# --- import -------------------------------------------------------------------------------


def import_room(
    db: Session,
    data: dict[str, Any],
    name: str | None = None,
    parent_room_id: str | None = None,
    principal=None,
) -> tuple[Room, list[str]]:
    """Create a room from exported JSON. Returns the room and warnings about things left out."""
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ImportError_("This is not an Agent Studio room export")
    if int(data.get("version") or 0) > VERSION:
        raise ImportError_("The export comes from a newer version of Agent Studio")
    spec = data.get("room") or {}
    agents_in = [a for a in data.get("agents") or [] if isinstance(a, dict) and a.get("name")]
    if not agents_in:
        raise ImportError_("The export contains no agents")
    warnings: list[str] = []

    strategy = spec.get("strategy") if spec.get("strategy") in STRATEGIES else "manager"
    if strategy != spec.get("strategy"):
        warnings.append(f"Unknown strategy '{spec.get('strategy')}', using manager")

    def allowed(area: str, item_id: str) -> bool:
        return principal is None or principal.can(area, "view", item_id)

    # Only knowledge bases and MCP servers the importing user may see are linked.
    kb_by_name = {kb.name: kb.id for kb in db.scalars(select(KnowledgeBase)) if allowed("knowledge", kb.id)}
    kb_ids = []
    for kb_name in spec.get("knowledge_bases") or []:
        if kb_name in kb_by_name:
            kb_ids.append(kb_by_name[kb_name])
        else:
            warnings.append(f"Knowledge base '{kb_name}' not found – not assigned")
    check_room_capacity(db)
    room = Room(
        # Imports and templates never fail on a name already taken: "Name (2)".
        name=unique_name(db, Room.name, (name or spec.get("name") or "Room")[:200], limit=200),
        description=str(spec.get("description") or ""),
        strategy=strategy,
        config={},
        limits=dict(spec.get("limits") or {}),
        approvals_enabled=bool(spec.get("approvals_enabled", True)),
        kb_ids=kb_ids,
        parent_room_id=parent_room_id,
    )
    db.add(room)
    db.flush()

    fallback = default_model(db, room.id)
    servers = {s.name: s.id for s in db.scalars(select(McpServer)) if allowed("mcp", s.id)}
    connector_ids = {c.name: c.id for c in db.scalars(select(Connector)) if allowed("connectors", c.id)}
    lead_index = next((i for i, a in enumerate(agents_in) if a.get("lead")), 0)
    created: list[Agent] = []
    cat_by_name = {c.name: c.id for c in db.scalars(select(PromptCategory))}
    names = {c.id: c.name for c in db.scalars(select(PromptCategory))}
    snip_by_name = {(names.get(s.category_id), s.name): s.id for s in db.scalars(select(PromptSnippet))}
    custom_by_name = {t.name: t.id for t in db.scalars(select(CustomTool)) if allowed("custom_tools", t.id)}
    used: set[str] = set()
    for i, item in enumerate(agents_in):
        provider, model = item.get("provider"), item.get("model")
        if provider not in PROVIDERS or not model:
            if provider:
                warnings.append(f"{item['name']}: provider '{provider}' is not available, using {fallback[0]}")
            provider, model = fallback
        tools = []
        for t in item.get("tools") or []:
            entry = {"name": t} if isinstance(t, str) else dict(t)
            name = str(entry.get("name") or "")
            if name.startswith("custom:") and name[7:] in custom_by_name:
                tools.append({**entry, "name": f"custom:{custom_by_name[name[7:]]}"})
            elif entry.get("name") in TOOLS:
                tools.append(entry)
            else:
                warnings.append(f"{item['name']}: tool '{entry.get('name')}' is not available")
        mcp = []
        for m in item.get("mcp") or []:
            server_id = servers.get(m.get("server"))
            if server_id:
                mcp.append({"server_id": server_id, "tools": m.get("tools")})
            else:
                warnings.append(f"{item['name']}: MCP server '{m.get('server')}' not found")
        connectors = []
        for c in item.get("connectors") or []:
            if cid := connector_ids.get(c.get("connector")):
                connectors.append({"connector_id": cid, "tools": c.get("tools")})
            else:
                warnings.append(f"{item['name']}: connection '{c.get('connector')}' not found")
        kinds = [cat_by_name[n] for n in item.get("prompt_categories") or [] if n in cat_by_name]
        prompt_ids = []
        for ref in item.get("prompts") or []:
            sid = snip_by_name.get((ref.get("category"), ref.get("prompt")))
            if sid:
                prompt_ids.append(sid)
            else:
                warnings.append(f"{item['name']}: prompt '{ref.get('prompt')}' not found in the prompt library")
        skill_ids = _skill_ids(db, item.get("skills") or [], warnings, item["name"])
        agent = Agent(
            room_id=room.id,
            skills=skill_ids,
            # The manager always comes first.
            position=0 if i == lead_index else i + 1,
            name=_distinct(str(item["name"])[:200], used),
            description=str(item.get("description") or ""),
            system_prompt=str(item.get("system_prompt") or ""),
            provider=provider,
            model=model,
            params=dict(item.get("params") or {}) if provider == item.get("provider") else {},
            tools=tools,
            mcp=mcp,
            connectors=connectors,
            prompt_categories=kinds,
            prompts=prompt_ids,
            routing={
                role: dict(spec)
                for role, spec in (item.get("routing") or {}).items()
                if isinstance(spec, dict) and spec.get("provider") in PROVIDERS and spec.get("model")
            },
            max_steps=int(item.get("max_steps") or 20),
            color=str(item.get("color") or ""),
        )
        db.add(agent)
        created.append(agent)
    db.flush()
    room.lead_agent_id = created[lead_index].id

    config = json.loads(json.dumps(spec.get("config") or {}))
    config.pop("approval_rules", None)
    if config.get("skills"):
        config["skills"] = _skill_ids(db, config["skills"], warnings, room.name)
    review = config.get("review")
    if isinstance(review, dict):
        critic = review.pop("critic", None)
        valid = isinstance(critic, int) and 0 <= critic < len(created) and critic != lead_index
        review["critic_agent_id"] = created[critic].id if valid else None
        if review.get("enabled") and not valid:
            review["enabled"] = False
            warnings.append("The quality loop's critic is missing – the loop was switched off")
    workflow = config.get("workflow")
    if isinstance(workflow, dict):
        from .engine.strategies.workflow import WorkflowError, validate

        for node in workflow.get("nodes") or []:
            step = node.get("data") if isinstance(node, dict) else None
            if isinstance(step, dict) and "agent" in step:
                index = step.pop("agent")
                if isinstance(index, int) and not isinstance(index, bool) and 0 <= index < len(created):
                    step["agent_id"] = created[index].id
        try:
            config["workflow"] = validate(workflow, {a.id for a in created})
        except (WorkflowError, AttributeError, TypeError) as exc:
            # The room is still created; the flow has to be drawn again in the workflow editor.
            config.pop("workflow")
            warnings.append(f"The workflow could not be imported ({exc}) – draw it again in the workflow editor")
            if strategy == "workflow":
                room.strategy = "manager"
    room.config = config
    _add_schedules(db, room, spec.get("schedules"), principal, warnings)
    _add_eval_sets(db, room, data.get("eval_sets"), principal, warnings)
    # A package: the rooms below this one (they share its record tables – records.owner()).
    for child in data.get("children") or []:
        if isinstance(child, dict):
            db.flush()
            _, more = import_room(db, child, parent_room_id=room.id, principal=principal)
            warnings += more
    return room, warnings


def _add_eval_sets(db: Session, room: Room, items: Any, principal, warnings: list[str]) -> None:
    """Test sets shipped with a template: [{name, description, pass_score, cases: [{name, input, expected,
    criteria, checks}]}] – the room's regression tests (evals.py)."""
    from .evals import validate_checks
    from .models import EvalCase, EvalSet

    for spec in items or []:
        if not isinstance(spec, dict) or not spec.get("name"):
            continue
        es = EvalSet(
            room_id=room.id,
            name=str(spec["name"])[:200],
            description=str(spec.get("description") or ""),
            pass_score=float(spec.get("pass_score") or 7.0),
            judge=dict(spec["judge"]) if isinstance(spec.get("judge"), dict) else {},
            user_id=getattr(principal, "user_id", None) or None,
        )
        for i, case in enumerate(spec.get("cases") or []):
            if not isinstance(case, dict) or not case.get("input"):
                continue
            try:
                checks = validate_checks(case.get("checks") or [])
            except ValueError as exc:
                warnings.append(f"Test '{case.get('name', i)}': {exc}")
                checks = []
            es.cases.append(
                EvalCase(
                    position=i,
                    name=str(case.get("name") or "")[:200],
                    input=str(case["input"]),
                    expected=str(case.get("expected") or ""),
                    criteria=str(case.get("criteria") or ""),
                    checks=checks,
                )
            )
        db.add(es)


def _add_schedules(db: Session, room: Room, items: Any, principal, warnings: list[str]) -> None:
    """Schedules a template brings along (export does not include them): switched off until you turn them on."""
    from .models import Schedule
    from .scheduler import ScheduleError, refresh_next_run, validate_trigger

    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict) or not item.get("name"):
            continue
        timezone = str(item.get("timezone") or "Europe/Prague")
        try:
            trigger = validate_trigger(item.get("trigger") or {"type": "manual"}, timezone)
        except (ScheduleError, ValueError, TypeError) as exc:
            warnings.append(f"Schedule '{item['name']}' left out: {exc}")
            continue
        schedule = Schedule(
            room_id=room.id,
            user_id=getattr(principal, "user_id", None),
            name=str(item["name"])[:200],
            prompt=str(item.get("prompt") or ""),
            trigger=trigger,
            timezone=timezone,
            conversation_mode=item.get("conversation_mode") if item.get("conversation_mode") == "ongoing" else "new",
            auto_approve=False,
            enabled=False,
        )
        refresh_next_run(schedule)
        db.add(schedule)


def _skill_ids(db: Session, names: list, warnings: list[str], who: str) -> list[str]:
    """Skill names of a template → ids here; a missing built-in skill is added from the library."""
    from .skills import SkillError, install_builtin

    ids = []
    for name in names:
        skill = db.scalar(select(Skill).where(Skill.name == str(name)))
        if skill is None:
            try:
                skill = install_builtin(db, str(name), None)
            except SkillError:
                warnings.append(f"{who}: skill '{name}' not found")
                continue
        ids.append(skill.id)
    return list(dict.fromkeys(ids))


# --- saved templates (files in data/templates) ----------------------------------------------


def _templates_dir() -> Path:
    path = get_settings().data_dir / "templates"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _summary(tid: str, name: str, description: str, data: dict, builtin: bool) -> dict[str, Any]:
    agents = data.get("agents") or []
    review = (data.get("room") or {}).get("config", {}).get("review") or {}
    return {
        "id": tid,
        "name": name,
        "description": description,
        "builtin": builtin,
        "strategy": (data.get("room") or {}).get("strategy"),
        "agents": [{"name": a.get("name"), "color": a.get("color", ""), "lead": bool(a.get("lead"))} for a in agents],
        "review": bool(review.get("enabled")),
    }


def list_templates(lang: str) -> list[dict[str, Any]]:
    out = [_summary(t["id"], t["name"], t["description"], t["data"], True) for t in builtin_templates(lang)]
    saved = []
    for path in _templates_dir().glob("*.json"):
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
            saved.append(
                (
                    doc.get("created_at", ""),
                    _summary(path.stem, doc["name"], doc.get("description", ""), doc["data"], False)
                    | {"version": doc.get("version", 1), "updated_at": doc.get("updated_at") or doc.get("created_at")},
                )
            )
        except (OSError, ValueError, KeyError):
            continue
    return out + [s for _, s in sorted(saved, key=lambda x: x[0], reverse=True)]


def get_template(tid: str, lang: str) -> dict[str, Any] | None:
    for t in builtin_templates(lang):
        if t["id"] == tid:
            return t["data"]
    if not re.fullmatch(r"[0-9a-f]{32}", tid):
        return None
    path = _templates_dir() / f"{tid}.json"
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))["data"]


def save_template(name: str, description: str, data: dict[str, Any], user_id: str | None = None) -> dict[str, Any]:
    tid = uuid.uuid4().hex
    doc = {
        "name": name,
        "description": description,
        "created_at": datetime.now(UTC).isoformat(),
        "version": 1,
        "user_id": user_id,
        "data": data,
    }
    (_templates_dir() / f"{tid}.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    return _summary(tid, name, description, data, False)


TEMPLATE_HISTORY = 50  # earlier versions kept in the template's file


def _template_path(tid: str) -> Path | None:
    if not re.fullmatch(r"[0-9a-f]{32}", tid):
        return None
    path = _templates_dir() / f"{tid}.json"
    return path if path.is_file() else None


def _template_doc(tid: str) -> dict[str, Any] | None:
    path = _template_path(tid)
    return json.loads(path.read_text(encoding="utf-8")) if path else None


def template_snapshot(doc: dict[str, Any]) -> dict[str, Any]:
    """What a template version consists of (for the diff): its name, description, room settings and team."""
    data = doc.get("data") or {}
    return {
        "name": doc.get("name", ""),
        "description": doc.get("description", ""),
        "room": data.get("room") or {},
        "agents": data.get("agents") or [],
    }


def template_versions(tid: str) -> list[dict[str, Any]] | None:
    """Newest first: the current state, then the earlier ones."""
    doc = _template_doc(tid)
    if doc is None:
        return None
    current = {k: doc.get(k) for k in ("name", "description", "data", "user_id", "note")}
    current["version"] = doc.get("version", 1)
    current["saved_at"] = doc.get("updated_at") or doc.get("created_at", "")
    return [current, *reversed(doc.get("history") or [])]


def update_template(
    tid: str, name: str, description: str, data: dict[str, Any] | None, user_id: str | None, note: str = ""
) -> dict[str, Any] | None:
    """A new version: renamed and/or the team saved again from a room; the previous one goes to the history."""
    doc = _template_doc(tid)
    if doc is None:
        return None
    previous = {
        "version": doc.get("version", 1),
        "name": doc.get("name", ""),
        "description": doc.get("description", ""),
        "data": doc.get("data") or {},
        "user_id": doc.get("user_id"),
        "note": doc.get("note", ""),
        "saved_at": doc.get("updated_at") or doc.get("created_at", ""),
    }
    new = {**doc, "name": name, "description": description, "data": data if data is not None else doc["data"]}
    if template_snapshot(new) == template_snapshot(doc):
        return _summary(tid, doc["name"], doc.get("description", ""), doc["data"], False) | {
            "version": doc.get("version", 1)
        }
    new["history"] = [*(doc.get("history") or []), previous][-TEMPLATE_HISTORY:]
    new["version"] = previous["version"] + 1
    new["updated_at"] = datetime.now(UTC).isoformat()
    new["user_id"], new["note"] = user_id, note
    _template_path(tid).write_text(json.dumps(new, ensure_ascii=False, indent=2), encoding="utf-8")
    return _summary(tid, name, description, new["data"], False) | {"version": new["version"]}


def delete_template(tid: str) -> bool:
    if not re.fullmatch(r"[0-9a-f]{32}", tid):
        return False
    path = _templates_dir() / f"{tid}.json"
    if not path.is_file():
        return False
    path.unlink()
    return True


# --- built-in team templates ----------------------------------------------------------------


def _agent(name, description, prompt, tools=(), color="", lead=False, max_steps=20, skills=()):
    # provider/model None: the importing room's default model is used.
    return {
        "skills": list(skills),
        "name": name,
        "description": description,
        "system_prompt": prompt,
        "provider": None,
        "model": None,
        "params": {},
        "tools": [{"name": t} for t in tools],
        "max_steps": max_steps,
        "color": color,
        "lead": lead,
        "mcp": [],
    }


def _room(name, description, strategy, agents, config=None):
    return {
        "format": FORMAT,
        "version": VERSION,
        "room": {
            "name": name,
            "description": description,
            "strategy": strategy,
            "config": config or {},
            "limits": {},
            "approvals_enabled": True,
            "knowledge_bases": [],
        },
        "agents": agents,
    }


def builtin_templates(lang: str) -> list[dict[str, Any]]:
    cs = lang != "en"
    t = (lambda c, e: c) if cs else (lambda c, e: e)
    lang_rule = " Odpovídej česky." if cs else ""
    manager = t("Manažer", "Manager")
    return [
        {
            "id": "builtin-research",
            "name": t("Výzkum a report", "Research & report"),
            "description": t(
                "Manažer, výzkumník a autor sepíšou podložený report jako dokument; kritik hlídá kvalitu.",
                "A manager, researcher and writer produce a sourced report document; a critic checks quality.",
            ),
            "data": _room(
                t("Výzkum a report", "Research & report"),
                t("Rešerše na webu → strukturovaný report (DOCX/PDF)", "Web research → structured report (DOCX/PDF)"),
                "manager",
                [
                    _agent(
                        manager,
                        t("Plánuje rešerši a skládá report", "Plans the research and assembles the report"),
                        t(
                            "Jsi manažer výzkumného týmu. Ujasni si otázku (když je nejasná, zeptej se uživatele), "
                            "rozděl rešerši výzkumníkovi a nech autora sepsat report. Výsledek shrň a uveď, "
                            "kde je dokument.",
                            "You lead a research team. Clarify the question (ask the user if it is unclear), give "
                            "the research to the researcher and let the writer produce the report. Summarise the "
                            "result and say where the document is.",
                        )
                        + lang_rule,
                        tools=["ask_user"],
                        color="#6d5efc",
                        lead=True,
                    ),
                    _agent(
                        t("Výzkumník", "Researcher"),
                        t("Hledá a ověřuje informace na webu", "Finds and verifies information on the web"),
                        t(
                            "Jsi pečlivý výzkumník. Hledej na webu, čti zdroje, ověřuj fakta z více míst a ke "
                            "každému tvrzení uveď odkaz. Odděluj fakta od odhadů.",
                            "You are a careful researcher. Search the web, read sources, cross-check facts and "
                            "cite a link for every claim. Separate facts from estimates.",
                        ),
                        tools=["web_search", "fetch_url"],
                        color="#17a398",
                    ),
                    _agent(
                        t("Autor reportu", "Report writer"),
                        t("Píše přehledné reporty a dokumenty", "Writes clear reports and documents"),
                        t(
                            "Z podkladů napiš přehledný report: shrnutí, hlavní zjištění, detaily, zdroje. "
                            "Ulož ho nástrojem create_document jako reports/<název>.docx.",
                            "Turn the material into a clear report: summary, key findings, details, sources. "
                            "Save it with create_document as reports/<name>.docx.",
                        ),
                        tools=["create_document", "create_spreadsheet"],
                        color="#e8913a",
                    ),
                    _agent(
                        t("Kritik", "Critic"),
                        t("Kontroluje kvalitu reportu", "Checks the report's quality"),
                        t(
                            "Jsi přísný recenzent výzkumných reportů. Kritéria: odpovídá přesně na otázku; každé "
                            "faktické tvrzení má zdroj; žádné vymyšlené údaje; jasná struktura se shrnutím; "
                            "srozumitelný jazyk.",
                            "You strictly review research reports. Criteria: answers exactly the question; every "
                            "factual claim has a source; no invented data; clear structure with a summary; "
                            "plain language.",
                        ),
                        tools=["list_files", "read_file"],
                        color="#e5484d",
                        max_steps=10,
                    ),
                ],
                {"review": {"enabled": True, "critic": 3, "min_rounds": 1, "max_rounds": 2}},
            ),
        },
        {
            "id": "builtin-dev",
            "name": t("Vývoj softwaru", "Software development"),
            "description": t(
                "Manažer, programátor a tester: napíšou a ověří kód v pracovní složce.",
                "A manager, developer and tester write and verify code in the workspace.",
            ),
            "data": _room(
                t("Vývoj softwaru", "Software development"),
                t("Kód, testy a kontrola v pracovní složce", "Code, tests and review in the workspace"),
                "manager",
                [
                    _agent(
                        manager,
                        t("Rozděluje vývojové úkoly", "Splits development tasks"),
                        t(
                            "Vedeš malý vývojový tým. Navrhni řešení, zadej implementaci programátorovi a ověření "
                            "testerovi. Nakonec popiš, co vzniklo a jak to spustit.",
                            "You lead a small dev team. Design the solution, give the implementation to the "
                            "developer and the verification to the tester. Finally describe what was built and "
                            "how to run it.",
                        )
                        + lang_rule,
                        color="#6d5efc",
                        lead=True,
                    ),
                    _agent(
                        t("Programátor", "Developer"),
                        t("Píše a spouští kód", "Writes and runs code"),
                        t(
                            "Jsi zkušený programátor. Piš čistý, otestovatelný kód do pracovní složky, spouštěj "
                            "ho a opravuj chyby, dokud nefunguje.",
                            "You are a senior developer. Write clean, testable code into the workspace, run it "
                            "and fix errors until it works.",
                        ),
                        tools=["list_files", "read_file", "write_file", "run_python"],
                        color="#3b82f6",
                    ),
                    _agent(
                        t("Tester", "Tester"),
                        t("Píše testy a hledá chyby", "Writes tests and hunts bugs"),
                        t(
                            "Jsi tester. Napiš testy hraničních případů, spusť je a nahlas, co selhalo a proč.",
                            "You are a tester. Write edge-case tests, run them and report what failed and why.",
                        ),
                        tools=["list_files", "read_file", "write_file", "run_python"],
                        color="#8b5cf6",
                    ),
                ],
            ),
        },
        {
            "id": "builtin-content",
            "name": t("Obsah a copywriting", "Content & copywriting"),
            "description": t(
                "Pipeline: autor napíše text, editor ho učeše a zkrátí.",
                "Pipeline: a writer drafts the text, an editor tightens it.",
            ),
            "data": _room(
                t("Obsah a copywriting", "Content & copywriting"),
                t("Texty na web, sociální sítě a e-maily", "Copy for web, social media and e-mail"),
                "pipeline",
                [
                    _agent(
                        manager,
                        t("Shrne výsledek pipeline", "Wraps up the pipeline"),
                        t(
                            "Předej finální verzi textu uživateli, bez dalších úprav.",
                            "Hand the final version of the text to the user without further changes.",
                        )
                        + lang_rule,
                        color="#6d5efc",
                        lead=True,
                    ),
                    _agent(
                        t("Autor", "Writer"),
                        t("Píše první verzi textu", "Writes the first draft"),
                        t(
                            "Jsi copywriter. Napiš poutavý, konkrétní text pro zadanou cílovou skupinu a kanál. "
                            "Žádné prázdné fráze.",
                            "You are a copywriter. Write engaging, concrete copy for the given audience and "
                            "channel. No empty phrases.",
                        ),
                        color="#e8913a",
                    ),
                    _agent(
                        t("Editor", "Editor"),
                        t("Zkracuje a zpřesňuje", "Tightens and sharpens"),
                        t(
                            "Jsi editor. Zkrať text o třetinu, oprav gramatiku a stylistiku, zachovej význam. "
                            "Vrať jen výslednou verzi.",
                            "You are an editor. Cut the text by a third, fix grammar and style, keep the meaning. "
                            "Return only the final version.",
                        ),
                        color="#17a398",
                    ),
                ],
            ),
        },
        {
            "id": "builtin-brainstorm",
            "name": t("Brainstorming", "Brainstorming"),
            "description": t(
                "Diskuse tří pohledů (vizionář, skeptik, praktik); manažer shrne závěr.",
                "Three viewpoints discuss (visionary, sceptic, pragmatist); the manager sums up.",
            ),
            "data": _room(
                t("Brainstorming", "Brainstorming"),
                t("Nápady a jejich oponentura", "Ideas and their critique"),
                "discussion",
                [
                    _agent(
                        manager,
                        t("Moderuje a shrnuje", "Moderates and sums up"),
                        t(
                            "Moderuješ diskusi. Na konci shrň nejlepší nápady, rizika a doporučený další krok.",
                            "You moderate the discussion. At the end summarise the best ideas, the risks and the "
                            "recommended next step.",
                        )
                        + lang_rule,
                        color="#6d5efc",
                        lead=True,
                    ),
                    _agent(
                        t("Vizionář", "Visionary"),
                        t("Přichází s odvážnými nápady", "Brings bold ideas"),
                        t(
                            "Přicházej s odvážnými, neotřelými nápady a rozvíjej nápady ostatních.",
                            "Come up with bold, original ideas and build on the others' ideas.",
                        ),
                        color="#e8913a",
                    ),
                    _agent(
                        t("Skeptik", "Sceptic"),
                        t("Hledá slabiny a rizika", "Looks for weaknesses and risks"),
                        t(
                            "Hledej slabá místa, rizika a skryté náklady. Buď konkrétní a věcný.",
                            "Look for weak spots, risks and hidden costs. Be concrete and factual.",
                        ),
                        color="#e5484d",
                    ),
                    _agent(
                        t("Praktik", "Pragmatist"),
                        t("Převádí nápady na kroky", "Turns ideas into steps"),
                        t(
                            "Převáděj nápady na proveditelné kroky s odhadem času a nákladů.",
                            "Turn ideas into feasible steps with time and cost estimates.",
                        ),
                        color="#17a398",
                    ),
                ],
            ),
        },
        {
            "id": "builtin-idea-to-tasks",
            "name": t("Od nápadu k úkolům", "From idea to tasks"),
            "description": t(
                "Vyzpovídá vás k nápadu, sepíše specifikaci a rozloží ji na úkoly na tabuli včetně závislostí "
                "(skilly grilling, to-spec, to-tickets od Matta Pococka).",
                "Interviews you about an idea, writes a spec and breaks it into tasks on the board with their "
                "dependencies (Matt Pocock's grilling, to-spec and to-tickets skills).",
            ),
            "data": _room(
                t("Od nápadu k úkolům", "From idea to tasks"),
                t("Výslech → specifikace → úkoly na tabuli", "Interview → spec → tasks on the board"),
                "single",
                [
                    _agent(
                        t("Plánovač", "Planner"),
                        t(
                            "Vyzpovídá, sepíše specifikaci a naplánuje úkoly",
                            "Interviews, writes the spec and plans the tasks",
                        ),
                        t(
                            "Pomáháš proměnit nápad v jasně zadanou práci. Postupuj ve třech krocích a každý "
                            "začni načtením skillu nástrojem use_skill:\n"
                            "1. grilling – vyzpovídej uživatele v kolech, dokud nejsou všechna rozhodnutí jasná. "
                            "Nic nestav, dokud uživatel nepotvrdí, že si rozumíte.\n"
                            "2. to-spec – z rozhovoru sepiš specifikaci do souboru specs/<nazev>.md.\n"
                            "3. to-tickets – navrhni rozpad na úkoly se závislostmi, nech si ho schválit a pak "
                            "úkoly založ na tabuli (task_create s depends_on).\n"
                            "Uživatel může krok vyvolat i sám zprávou /grilling, /to-spec nebo /to-tickets. "
                            "Na konci každého kroku řekni, co vzniklo a co bude dál.",
                            "You help turn an idea into clearly specified work. Go in three steps and start each "
                            "by loading its skill with use_skill:\n"
                            "1. grilling – interview the user in rounds until every decision is settled. Build "
                            "nothing until the user confirms you share an understanding.\n"
                            "2. to-spec – write the spec from the conversation to specs/<name>.md.\n"
                            "3. to-tickets – propose a breakdown into tasks with dependencies, get it approved, "
                            "then create the tasks on the board (task_create with depends_on).\n"
                            "The user may also call a step with a message /grilling, /to-spec or /to-tickets. "
                            "At the end of each step, say what was produced and what comes next.",
                        )
                        + lang_rule,
                        tools=[
                            "ask_user",
                            "list_files",
                            "read_file",
                            "write_file",
                            "task_create",
                            "task_list",
                            "task_get",
                        ],
                        color="#e5484d",
                        lead=True,
                        max_steps=30,
                        skills=["grilling", "to-spec", "to-tickets"],
                    ),
                ],
            ),
        },
        job_search_template(lang),
        *business_templates(lang),
    ]


def _distinct(name: str, used: set[str]) -> str:
    """Agents of one room have different names (a hand-edited export may repeat one)."""
    candidate, n = name, 1
    while fold(candidate.strip()) in used:
        n += 1
        candidate = f"{name[:190]} ({n})"
    used.add(fold(candidate.strip()))
    return candidate
