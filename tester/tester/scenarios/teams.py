"""Rooms, agents, runs and the team strategies (all with the offline demo model)."""

import json

from ..framework import T, agent_body, group, scenario

group(
    "rooms",
    {"cs": "Pokoje a agenti", "en": "Rooms and agents"},
    {
        "cs": "Vytvoření a úpravy pokoje a agentů, verze agentů, export a import.",
        "en": "Creating and editing rooms and agents, agent versions, export and import.",
    },
)
group(
    "runs",
    {"cs": "Běhy a konverzace", "en": "Runs and conversations"},
    {
        "cs": "Zpráva → běh → živý průběh (SSE) → odpověď, navazující zprávy, hodnocení, opakování, schválení.",
        "en": "Message → run → live stream (SSE) → answer, follow-ups, rating, rerun, approvals.",
    },
)
group(
    "strategies",
    {"cs": "Strategie týmu", "en": "Team strategies"},
    {
        "cs": "Manažer s týmem, pipeline, diskuse, workflow a hierarchie pokojů.",
        "en": "Manager with a team, pipeline, discussion, workflow and room hierarchy.",
    },
)


def need_rooms(t: T) -> None:
    if not t.can("rooms", "edit"):
        t.skip("The key's user cannot create rooms (rooms: edit) – these scenarios need their own test room")


@scenario("rooms", "crud", {"cs": "Pokoj: vytvořit, upravit, smazat", "en": "Room: create, edit, delete"})
async def room_crud(t: T):
    need_rooms(t)
    room = await t.room("CRUD", strategy="manager")
    t.check(room["lead_agent_id"], "a new room gets its manager")
    updated = t.status(
        await t.api.put(f"/api/rooms/{room['id']}", json={**room, "description": "Upraveno testerem"}), 200
    )
    t.check(updated["description"] == "Upraveno testerem", "description saved")
    history = t.status(await t.api.get(f"/api/rooms/{room['id']}/versions"), 200, what="room versions")
    t.check(history[0]["version"] >= 2 and "description" in history[0]["changed"], "the change is a new version")
    back = t.status(
        await t.api.post(f"/api/rooms/{room['id']}/versions/{history[1]['version']}/restore"), 200, what="restore"
    )
    t.check(back["description"] != "Upraveno testerem", "restoring the previous version brings the description back")
    r = await t.api.put(f"/api/rooms/{room['id']}", json={**room, "strategy": "no-such-strategy"})
    t.check(r.status_code == 400, f"unknown strategy refused ({r.status_code})")
    r = await t.api.delete(f"/api/agents/{room['lead_agent_id']}")
    t.check(r.status_code in (400, 409), f"the manager cannot be deleted ({r.status_code})")
    listed = t.status(await t.api.get("/api/rooms"), 200)
    t.check(any(x["id"] == room["id"] for x in listed), "the room is listed")


@scenario("rooms", "agents", {"cs": "Agenti a jejich verze", "en": "Agents and their versions"})
async def agents(t: T):
    need_rooms(t)
    room = await t.room("Agenti")
    a = t.status(await t.api.post(f"/api/rooms/{room['id']}/agents", json=agent_body("Analytik")), 201)
    t.check(a["version"] == 1, "a new agent starts at version 1")
    changed = t.status(
        await t.api.put(f"/api/agents/{a['id']}", json={**agent_body("Analytik"), "system_prompt": "Nový prompt"}), 200
    )
    t.check(changed["version"] == 2, "a change creates version 2")
    versions = t.status(await t.api.get(f"/api/agents/{a['id']}/versions"), 200)
    t.check(len(versions) == 2 and "system_prompt" in versions[0]["changed"], "history shows what changed")
    restored = t.status(await t.api.post(f"/api/agents/{a['id']}/versions/1/restore"), 200)
    t.check(
        restored["system_prompt"] == "Jsi Analytik. Odpovídej stručně.", "restoring version 1 brings the prompt back"
    )
    dup = t.status(await t.api.post(f"/api/agents/{a['id']}/duplicate"), 201, what="duplicate")
    t.status(await t.api.delete(f"/api/agents/{dup['id']}"), 204, what="delete the copy")
    bad = await t.api.post(f"/api/rooms/{room['id']}/agents", json={**agent_body("X"), "provider": "nope"})
    t.check(bad.status_code in (400, 422), f"unknown provider refused ({bad.status_code})")


@scenario("rooms", "prompts", {"cs": "Knihovna promptů podle druhu agenta", "en": "Prompt library by kind of agent"})
async def prompt_library(t: T):
    need_rooms(t)
    if not t.can("prompts", "edit"):
        t.skip("The key's user cannot edit the prompt library (prompts: edit)")
    body = {"category_id": "developer", "name": t.name("Testy"), "content": "Vždy napiš testy."}
    snip = t.status(await t.api.post("/api/prompts/snippets", json=body), 201, what="create a prompt")
    t.cleanup(lambda: t.api.delete(f"/api/prompts/snippets/{snip['id']}"))
    room = await t.room("Prompty")
    lead = t.status(await t.api.get(f"/api/agents/{room['lead_agent_id']}"), 200)
    bad = await t.api.put(f"/api/agents/{lead['id']}", json={**lead, "prompts": [snip["id"]]})
    t.check(bad.status_code == 400, f"a developer prompt is refused for a manager ({bad.status_code})")
    assigned = {**lead, "prompt_categories": ["developer"], "prompts": [snip["id"]]}
    ok = t.status(await t.api.put(f"/api/agents/{lead['id']}", json=assigned), 200, what="assign the prompt")
    t.check(ok["prompts"] == [snip["id"]], "the prompt is assigned")
    changed = {**snip, "content": "Testy pokryjí okraje."}
    upd = t.status(await t.api.put(f"/api/prompts/snippets/{snip['id']}", json=changed), 200)
    t.check(upd["version"] == 2 and len(upd["used_by"]) == 1, "edit bumps the version and shows who uses it")


@scenario("rooms", "export", {"cs": "Export a import pokoje", "en": "Room export and import"})
async def export_import(t: T):
    need_rooms(t)
    room = await t.room("Export", members=2, strategy="pipeline")
    data = t.status(await t.api.get(f"/api/rooms/{room['id']}/export"), 200)
    t.check(data.get("format") == "agent-studio.room", "export format agent-studio.room")
    t.check("api_key" not in str(data).lower(), "the export carries no keys")
    imported = t.status(await t.api.post("/api/rooms/import", json={"data": data, "name": t.name("Import")}), 201)
    copy = imported.get("room", imported)
    t.cleanup(lambda: t.api.delete(f"/api/rooms/{copy['id']}"))
    agents = t.status(await t.api.get(f"/api/rooms/{copy['id']}/agents"), 200)
    t.check(len(agents) == 3, f"the copy has the manager and 2 members ({len(agents)})")


# --- runs ---------------------------------------------------------------------------------------------


@scenario("runs", "basic", {"cs": "Zpráva a odpověď", "en": "Message and answer"})
async def basic_run(t: T):
    need_rooms(t)
    room = await t.room("Běh")
    result = await t.run(room["id"], "Napiš krátký plán výletu.")
    run, events = result["run"], result["events"]
    t.check(run["status"] == "completed", f"run completed ({run['status']})")
    t.check(result["answer"].strip(), "the answer is not empty")
    types = {e["type"] for e in events}
    for needed in ("run_started", "agent_started", "text_delta", "agent_finished", "run_finished"):
        t.check(needed in types, f"stream has {needed}")
    t.check(run["input_tokens"] > 0 and run["output_tokens"] > 0, "tokens are counted")
    t.check(run.get("user_id") == t.me["id"], "the run belongs to the key's user")
    usage = t.status(await t.api.get(f"/api/runs/{run['id']}/usage"), 200, what="run cost breakdown")
    t.check(usage.get("rows") or usage.get("by_agent") or usage, "cost breakdown available")

    # A follow-up in the same conversation sees the history.
    follow = await t.run(room["id"], "A ještě jednu věc.", conv_id=result["conversation_id"])
    t.check(follow["run"]["status"] == "completed", "follow-up completed")
    conv = t.status(await t.api.get(f"/api/conversations/{result['conversation_id']}"), 200)
    t.check(len(conv["runs"]) == 2 and len(conv["messages"]) == 4, "the conversation has 2 runs and 4 messages")


@scenario("runs", "rating", {"cs": "Hodnocení a opakování", "en": "Rating and rerun"})
async def rating(t: T):
    need_rooms(t)
    room = await t.room("Hodnocení")
    result = await t.run(room["id"], "Shrň výhody plánování.")
    run_id = result["run"]["id"]
    rated = t.status(await t.api.put(f"/api/runs/{run_id}/rating", json={"rating": 4, "comment": "Test"}), 200)
    t.check(rated["rating"] == 4, "rating stored")
    r = await t.api.put(f"/api/runs/{run_id}/rating", json={"rating": 9})
    t.check(r.status_code == 422, "an out-of-range rating is refused")
    rerun = t.status(await t.api.post(f"/api/runs/{run_id}/rerun"), 202, what="rerun")
    events = await t.events(rerun["run_id"])
    t.check(events[-1]["data"]["status"] == "completed", "the rerun completed")
    again = t.status(await t.api.get(f"/api/runs/{rerun['run_id']}"), 200)["run"]
    t.check(again.get("rerun_of") == run_id, "the rerun points to the original")


@scenario(
    "runs",
    "approval",
    {"cs": "Schválení nástroje a otázka agenta", "en": "Tool approval and agent question"},
)
async def approval(t: T):
    need_rooms(t)
    room = await t.room("Schválení")
    tools = [{"name": "write_file", "require_approval": True}]
    t.status(
        await t.api.put(f"/api/agents/{room['lead_agent_id']}", json={**agent_body("Zapisovatel"), "tools": tools}),
        200,
    )
    conv_id, run_id = await t.send(room["id"], "Zapiš poznámku do souboru.")
    seen: dict[str, bool] = {}

    async def on_event(event):
        if event["type"] == "approval_required":
            seen["approval"] = True
            waiting = t.status(await t.api.get("/api/pending"), 200, what="pending overview")
            t.check(
                any(i["run_id"] == run_id and i["kind"] == "approval" for i in waiting["items"]),
                "the approval is in the 'waiting for you' overview",
            )
            ok = await t.api.post(
                f"/api/runs/{run_id}/approvals/{event['data']['approval_id']}", json={"approved": True}
            )
            t.check(ok.status_code == 200, "approval accepted")

    events = await t.events(run_id, on_event=on_event)
    t.check(seen.get("approval"), "the run asked for approval")
    t.check(events[-1]["data"]["status"] == "completed", "completed after the approval")
    files = t.status(await t.api.get(f"/api/rooms/{room['id']}/files"), 200)
    t.check("demo-notes.md" in str(files), "the approved tool wrote its file")

    # Approval center: decide in bulk, then a rule approves the tool without asking.
    _, run_id = await t.send(room["id"], "Zapiš další poznámku.")

    async def bulk(event):
        if event["type"] == "approval_required":
            ref = {"run_id": run_id, "id": event["data"]["approval_id"]}
            r = t.status(await t.api.post("/api/approvals/bulk", json={"items": [ref], "approved": True}), 200)
            t.check(r["done"] == [ref["id"]], "bulk approval decided it")

    await t.events(run_id, on_event=bulk)
    if t.can("rooms", "edit", room["id"]):
        made = t.status(
            await t.api.post(f"/api/rooms/{room['id']}/approval-rules", json={"tool": "write_file"}), 201, what="rule"
        )
        rule_id = made["rules"][0]["id"]
        result = await t.run(room["id"], "Zapiš třetí poznámku.")
        types = [e["type"] for e in result["events"]]
        t.check("approval_auto" in types and "approval_required" not in types, "the rule approved without asking")
        t.status(await t.api.delete(f"/api/rooms/{room['id']}/approval-rules/{rule_id}"), 200, what="remove rule")

    # ask_user: the agent asks, the API answers.
    tools = [{"name": "ask_user"}]
    t.status(
        await t.api.put(f"/api/agents/{room['lead_agent_id']}", json={**agent_body("Tazatel"), "tools": tools}), 200
    )
    _, run_id = await t.send(room["id"], "Napiš text.")

    async def answer(event):
        if event["type"] == "question_asked":
            seen["question"] = True
            qid = event["data"]["question_id"]
            r = await t.api.post(f"/api/runs/{run_id}/questions/{qid}", json={"answer": "Stručně"})
            t.check(r.status_code == 200, "answer accepted")

    events = await t.events(run_id, on_event=answer)
    t.check(seen.get("question"), "the agent asked a question")
    t.check(events[-1]["data"]["status"] == "completed", "completed after the answer")


@scenario("runs", "limits", {"cs": "Limit tokenů zastaví běh", "en": "A token limit stops the run"})
async def limits(t: T):
    need_rooms(t)
    room = await t.room("Limit", limits={"max_tokens": 60})
    # A tool call means a second model call – the limit is checked before every call.
    tools = [{"name": "list_files", "require_approval": False}]
    t.status(
        await t.api.put(f"/api/agents/{room['lead_agent_id']}", json={**agent_body("Pisálek"), "tools": tools}), 200
    )
    result = await t.run(room["id"], "Napiš dlouhý esej o historii Evropy.")
    t.check(result["run"]["status"] == "limit_reached", f"the run stopped ({result['run']['status']})")
    t.check(
        "limit" in (result["run"].get("error") or "").lower(), f"the reason is the limit: {result['run'].get('error')}"
    )


@scenario(
    "runs",
    "use_only",
    {"cs": "Pokoj, který smím jen používat", "en": "A room the user may only use"},
    {
        "cs": "Pro klíče bez práva vytvářet pokoje: běh v existujícím pokoji, úpravy musí API odmítnout.",
        "en": "For keys that cannot create rooms: a run in an existing room, edits must be refused.",
    },
)
async def use_only(t: T):
    if t.can("rooms", "edit"):
        t.skip("The key may edit rooms – covered by the other scenarios")
    rooms = t.status(await t.api.get("/api/rooms"), 200)
    usable = [r for r in rooms if t.can("rooms", "use", r["id"])]
    if not usable:
        t.skip("The key's user may not use any room")
    room = usable[0]
    result = await t.run(room["id"], "Krátký test z testeru.")
    t.cleanup(lambda: t.api.delete(f"/api/conversations/{result['conversation_id']}"))
    t.check(
        result["run"]["status"] in ("completed", "limit_reached", "failed"), f"the run ran ({result['run']['status']})"
    )
    if not t.can("rooms", "edit", room["id"]):
        r = await t.api.put(f"/api/rooms/{room['id']}", json={**room, "description": "hack"})
        t.check(r.status_code == 403, f"editing the room is refused ({r.status_code})")
        r = await t.api.post(f"/api/rooms/{room['id']}/agents", json=agent_body("Vetřelec"))
        t.check(r.status_code == 403, f"adding an agent is refused ({r.status_code})")
        r = await t.api.get(f"/api/rooms/{room['id']}/webhooks")
        t.check(r.status_code == 403, f"the room's webhooks stay hidden ({r.status_code})")


@scenario("runs", "isolation", {"cs": "Cizí konverzace nejsou vidět", "en": "Others' conversations stay hidden"})
async def isolation(t: T):
    rooms = t.status(await t.api.get("/api/rooms"), 200)
    seen = 0
    for room in rooms[:10]:
        convs = await t.api.get(f"/api/rooms/{room['id']}/conversations")
        if convs.status_code != 200:
            continue
        for c in convs.json():
            seen += 1
            if not t.can("rooms", "edit", room["id"]):
                t.check(c.get("user_id") in (None, t.me["id"]), f"conversation '{c['title']}' is the user's own")
    t.log(f"checked {seen} conversations")


# --- strategies ----------------------------------------------------------------------------------------


@scenario("strategies", "manager", {"cs": "Manažer deleguje na tým", "en": "Manager delegates to the team"})
async def manager(t: T):
    need_rooms(t)
    room = await t.room("Manažer", strategy="manager", members=2)
    result = await t.run(room["id"], "Připrav plán spuštění produktu.")
    t.check(result["run"]["status"] == "completed", "completed")
    delegations = [e for e in result["events"] if e["type"] == "tool_call" and e["data"].get("tool") == "delegate"]
    t.check(len(delegations) == 2, f"the manager delegated to both members ({len(delegations)})")
    agents = {e["data"].get("agent_id") or e.get("agent_id") for e in result["events"] if e["type"] == "agent_started"}
    t.check(len(agents) >= 3, "manager and members all worked")


@scenario("strategies", "pipeline", {"cs": "Pipeline", "en": "Pipeline"})
async def pipeline(t: T):
    need_rooms(t)
    room = await t.room("Pipeline", strategy="pipeline", members=3)
    result = await t.run(room["id"], "Navrhni název firmy.")
    t.check(result["run"]["status"] == "completed", "completed")
    started = [e for e in result["events"] if e["type"] == "agent_started"]
    t.check(len(started) >= 3, f"every member took a turn ({len(started)} agent runs)")


@scenario("strategies", "discussion", {"cs": "Diskuse", "en": "Discussion"})
async def discussion(t: T):
    need_rooms(t)
    room = await t.room("Diskuse", strategy="discussion", members=2, config={"rounds": 2})
    result = await t.run(room["id"], "Je lepší vlak nebo auto?")
    t.check(result["run"]["status"] == "completed", "completed")
    t.check(result["answer"].strip(), "the manager summed up")


@scenario("strategies", "workflow", {"cs": "Workflow s podmínkou", "en": "Workflow with a condition"})
async def workflow(t: T):
    need_rooms(t)
    room = await t.room("Workflow", members=2)
    a, b = room["members"]
    wf = {
        "nodes": [
            {"id": "s", "type": "start", "data": {}},
            {"id": "w", "type": "agent", "data": {"agent_id": a["id"], "prompt": "{{input}}"}},
            {"id": "c", "type": "condition", "data": {"mode": "contains", "value": "úkolu", "label": "Kontrola"}},
            {"id": "y", "type": "agent", "data": {"agent_id": b["id"], "prompt": "Uhlaď: {{prev}}"}},
            {"id": "x", "type": "end", "data": {"template": "VÝSLEDEK: {{prev}}"}},
            {"id": "n", "type": "end", "data": {"template": "NEPROŠLO"}},
        ],
        "edges": [
            {"id": "1", "source": "s", "target": "w"},
            {"id": "2", "source": "w", "target": "c"},
            {"id": "3", "source": "c", "target": "y", "branch": "true"},
            {"id": "4", "source": "c", "target": "n", "branch": "false"},
            {"id": "5", "source": "y", "target": "x"},
        ],
    }
    body = {**room, "strategy": "workflow", "config": {"workflow": wf}}
    t.status(await t.api.put(f"/api/rooms/{room['id']}", json=body), 200, what="save the workflow")
    loop = {**wf, "edges": [*wf["edges"], {"id": "6", "source": "y", "target": "w"}]}
    r = await t.api.put(f"/api/rooms/{room['id']}", json={**body, "config": {"workflow": loop}})
    t.check(r.status_code == 400, "a workflow with a loop is refused")
    result = await t.run(room["id"], "Napiš slogan.")
    t.check(result["run"]["status"] == "completed", "completed")
    t.check(result["answer"].startswith("VÝSLEDEK:"), "the 'true' branch reached its end template")


@scenario("strategies", "hierarchy", {"cs": "Delegování do podřízeného pokoje", "en": "Delegating to a sub-room"})
async def hierarchy(t: T):
    need_rooms(t)
    parent = await t.room("Nadřízený")
    child = await t.room("Podřízený")
    t.status(await t.api.put(f"/api/rooms/{child['id']}", json={**child, "parent_room_id": parent["id"]}), 200)
    tools = [{"name": "delegate_to_room"}]
    t.status(await t.api.put(f"/api/agents/{parent['lead_agent_id']}", json={**agent_body("Šéf"), "tools": tools}), 200)
    r = await t.api.put(f"/api/rooms/{parent['id']}", json={**parent, "parent_room_id": child["id"]})
    t.check(r.status_code == 400, "a cycle in the room tree is refused")
    result = await t.run(parent["id"], "Zjisti stav projektu.")
    t.check(result["run"]["status"] == "completed", "completed")
    t.check(any(e["type"] == "subrun_finished" for e in result["events"]), "the sub-room ran and answered")


group(
    "tasks",
    {"cs": "Tabule úkolů", "en": "Task board"},
    {
        "cs": "Úkol → práce týmu → kontrola (vrácení s poznámkou, schválení), filtry a viditelnost.",
        "en": "Task → team work → review (return with a note, approve), filters and visibility.",
    },
)


async def _task_status(t: T, task_id: str, wanted: str, timeout: float = 60) -> dict:
    import asyncio

    for _ in range(int(timeout * 4)):
        task = (await t.api.get(f"/api/tasks/{task_id}")).json()
        if task["status"] == wanted:
            return task
        await asyncio.sleep(0.25)
    t.check(False, f"the task reached '{wanted}' (it is '{task['status']}')")
    return task


@scenario(
    "tasks",
    "template",
    {"cs": "Proměnné pokoje a úkol ze šablony", "en": "Room variables and a task from a template"},
)
async def task_template(t: T):
    need_rooms(t)
    room = await t.room("Šablony")
    template = {
        "name": "Nabídka",
        "title": "Nabídka pro {{zakaznik}}",
        "body": "Připrav nabídku pro {{zakaznik}} jménem {{firma}}.",
        "due_in_days": 2,
        "fields": [
            {"key": "zakaznik", "label": "Zákazník", "type": "text", "required": True},
            {"key": "rozsah", "label": "Rozsah", "type": "select", "options": ["malý", "velký"]},
        ],
    }
    config = {**room["config"], "variables": [{"name": "firma", "value": "ACME"}], "task_templates": [template]}
    saved = t.status(await t.api.put(f"/api/rooms/{room['id']}", json={**room, "config": config}), 200)
    tpl = saved["config"]["task_templates"][0]
    t.check(bool(tpl.get("id")), "the template got an id")
    lead = t.status(await t.api.get(f"/api/agents/{room['lead_agent_id']}"), 200)
    t.status(await t.api.put(f"/api/agents/{lead['id']}", json={**lead, "system_prompt": "Jsi z {{firma}}."}), 200)
    preview = t.status(await t.api.get(f"/api/agents/{lead['id']}/prompt-preview"), 200)
    t.check(preview["text"].startswith("Jsi z ACME."), "the prompt preview fills in the variable")
    base = {"room_id": room["id"], "template_id": tpl["id"]}
    r = await t.api.post("/api/tasks/from-template", json={**base, "values": {}})
    t.check(r.status_code == 400, f"a required field must be filled in ({r.status_code})")
    body = {**base, "values": {"zakaznik": t.name("Novák"), "rozsah": "velký"}}
    task = t.status(await t.api.post("/api/tasks/from-template", json=body), 201, what="task from template")
    t.cleanup(lambda: t.api.delete(f"/api/tasks/{task['id']}"))
    t.check(task["title"].startswith("Nabídka pro "), "the title is filled in")
    t.check("- Rozsah: velký" in task["description"], "fields not in the text are listed under it")
    t.check(task["due_date"] is not None and task["template"]["name"] == "Nabídka", "due date and template kept")
    t.status(await t.api.post(f"/api/tasks/{task['id']}/start"), 202, what="start")
    await _task_status(t, task["id"], "review")


@scenario(
    "tasks",
    "series",
    {"cs": "Checklist, závislost mezi pokoji, opakování", "en": "Checklist, cross-room dependency, recurrence"},
)
async def task_series(t: T):
    need_rooms(t)
    first_room, second_room = await t.room("Rešerše"), await t.room("Psaní")
    body = {"room_id": first_room["id"], "title": t.name("zdroje"), "checklist": ["Články", "Zprávy"]}
    first = t.status(await t.api.post("/api/tasks", json=body), 201, what="first task")
    t.cleanup(lambda: t.api.delete(f"/api/tasks/{first['id']}"))
    t.check(len(first["checklist"]) == 2, "the checklist is saved")
    item = first["checklist"][0]["id"]
    ticked = t.status(await t.api.post(f"/api/tasks/{first['id']}/checklist/{item}", json={"done": True}), 200)
    t.check(ticked["checklist"][0]["done"], "an item can be ticked")
    body = {
        "room_id": second_room["id"],
        "title": t.name("článek"),
        "depends_on": [first["id"]],
        "recurrence": {"freq": "weekly", "interval": 1},
        "needs_review": False,
    }
    second = t.status(await t.api.post("/api/tasks", json=body), 201, what="dependent task")
    t.cleanup(lambda: t.api.delete(f"/api/tasks/{second['id']}"))
    t.check(second["blocked"], "the dependent task is blocked")
    r = await t.api.post(f"/api/tasks/{second['id']}/start")
    t.check(r.status_code == 400, f"a blocked task cannot start ({r.status_code})")
    t.status(await t.api.post(f"/api/tasks/{first['id']}/start"), 202, what="start the first")
    await _task_status(t, first["id"], "review")
    t.status(await t.api.post(f"/api/tasks/{first['id']}/review", json={"approve": True}), 200, what="approve")
    t.status(await t.api.post(f"/api/tasks/{second['id']}/start"), 202, what="start the second")
    done = await _task_status(t, second["id"], "done")
    nxt = done["recurrence"].get("next_id")
    t.check(bool(nxt), "a recurring task done creates the next occurrence")
    if nxt:
        t.cleanup(lambda: t.api.delete(f"/api/tasks/{nxt}"))
        following = t.status(await t.api.get(f"/api/tasks/{nxt}"), 200)
        t.check(following["status"] == "backlog" and following["series_id"] == second["id"], "it waits in the backlog")


@scenario("tasks", "flow", {"cs": "Úkol od zadání po schválení", "en": "A task from brief to approval"})
async def task_flow(t: T):
    need_rooms(t)
    room = await t.room("Úkoly")
    body = {"room_id": room["id"], "title": t.name("nabídka"), "description": "Připrav nabídku.", "priority": "high"}
    task = t.status(await t.api.post("/api/tasks", json=body), 201, what="create task")
    t.cleanup(lambda: t.api.delete(f"/api/tasks/{task['id']}"))
    t.status(await t.api.post(f"/api/tasks/{task['id']}/start"), 202, what="start")
    done = await _task_status(t, task["id"], "review")
    t.check(done["result"], "the result is on the card")
    waiting = t.status(await t.api.get("/api/pending"), 200, what="pending overview")
    t.check(any(x["id"] == task["id"] for x in waiting["reviews"]), "the task waits for review in the overview")
    r = await t.api.post(f"/api/tasks/{task['id']}/review", json={"approve": False})
    t.check(r.status_code == 400, "returning needs a note")
    t.status(
        await t.api.post(f"/api/tasks/{task['id']}/review", json={"approve": False, "feedback": "Doplň ceník"}),
        200,
        what="return with a note",
    )
    again = await _task_status(t, task["id"], "review")
    conv = t.status(await t.api.get(f"/api/conversations/{again['conversation_id']}"), 200)
    t.check(len(conv["runs"]) == 2, "the rework ran in the same conversation")
    final = t.status(await t.api.post(f"/api/tasks/{task['id']}/review", json={"approve": True}), 200)
    t.check(final["status"] == "done", "approved → done")
    listed = t.status(await t.api.get("/api/tasks", params={"room_id": room["id"], "priority": "high"}), 200)
    t.check([x["id"] for x in listed] == [task["id"]], "filters by room and priority")


@scenario("tasks", "visibility", {"cs": "Vidím jen úkoly svých pokojů", "en": "Only tasks of my rooms"})
async def task_visibility(t: T):
    tasks = t.status(await t.api.get("/api/tasks"), 200)
    for x in tasks:
        t.check(t.can("rooms", "view", x["room_id"]), f"task '{x['title']}' is in a room the user can view")
    rooms = t.status(await t.api.get("/api/rooms"), 200)
    viewing = [r for r in rooms if not t.can("rooms", "use", r["id"])]
    if viewing:
        r = await t.api.post("/api/tasks", json={"room_id": viewing[0]["id"], "title": "x"})
        t.check(r.status_code == 403, "no tasks in a room the user may only view")


@scenario(
    "tasks",
    "rooms_and_due",
    {"cs": "Úkol pro více pokojů a odložení termínu", "en": "A task for several rooms and a postponed due date"},
)
async def task_rooms_and_due(t: T):
    need_rooms(t)
    a, b = await t.room("Úkoly A"), await t.room("Úkoly B")
    made = t.status(
        await t.api.post("/api/tasks/batch", json={"room_ids": [a["id"], b["id"]], "title": t.name("inventura")}),
        201,
        what="create for two rooms",
    )
    t.check(sorted(x["room_id"] for x in made) == sorted([a["id"], b["id"]]), "every room got its own copy")
    for x in made:
        t.cleanup(lambda x=x: t.api.delete(f"/api/tasks/{x['id']}"))
    both = t.status(await t.api.get("/api/tasks", params={"room_id": f"{a['id']},{b['id']}"}), 200)
    t.check(len(both) == 2, "the board filters by several rooms")
    task = made[0]
    t.status(await t.api.put(f"/api/tasks/{task['id']}", json={**task, "due_date": "2030-01-10"}), 200)
    moved = t.status(
        await t.api.post(f"/api/tasks/{task['id']}/postpone", json={"due_date": "2030-01-20", "reason": "tester"}),
        200,
        what="postpone",
    )
    t.check(moved["due_date"] == "2030-01-20", "the new due date applies")
    t.check([h["due_date"] for h in moved["due_history"]] == ["2030-01-10"], "the original date stays on record")
    trimmed = {**moved, "due_history": []}
    r = await t.api.put(f"/api/tasks/{task['id']}", json=trimmed)
    if t.me.get("is_admin"):
        t.check(r.status_code == 200 and r.json()["due_history"] == [], "an administrator may remove earlier dates")
    else:
        t.check(r.status_code == 403, "only administrators may remove earlier dates")


@scenario("runs", "stats", {"cs": "Statistiky pokoje a rozpočet patra", "en": "Room statistics and a floor budget"})
async def stats(t: T):
    need_rooms(t)
    room = await t.room("Statistiky")
    _, run_id = await t.send(room["id"], "Napiš krátký plán.")
    await t.events(run_id)
    data = t.status(await t.api.get("/api/stats", params={"room_id": room["id"], "days": 7}), 200)
    row = data["rooms"][0]
    t.check(row["runs"] >= 1 and row["success_rate"] == 1.0, "the run counts as a success")
    t.check(len(data["daily"]) == 8, "one row per day of the window")
    floor = t.status(await t.api.post("/api/floors", json={"name": t.name("patro")}), 201, what="floor")
    t.cleanup(lambda: t.api.delete(f"/api/floors/{floor['id']}"))
    t.status(await t.api.put(f"/api/rooms/{room['id']}/floor", json={"floor_id": floor["id"]}), 200)
    body = {"name": floor["name"], "budget_usd": 0}
    t.status(await t.api.put(f"/api/floors/{floor['id']}", json=body), 200, what="budget")
    _, run_id = await t.send(room["id"], "Další plán.")
    events = await t.events(run_id)
    end = next((e for e in events if e["type"] == "run_finished"), {"data": {}})
    t.check(end["data"].get("status") == "limit_reached", "a spent floor budget stops the run")


@scenario("rooms", "custom_tools", {"cs": "Vlastní nástroje (HTTP, Python)", "en": "Custom tools (HTTP, Python)"})
async def custom_tools(t: T):
    need_rooms(t)
    if not t.can("custom_tools", "edit"):
        t.skip("The key's user cannot create custom tools (custom_tools: edit)")
    name = "t_" + t.name("tool").lower().replace(" ", "_").replace("-", "_")[:30]
    name = "".join(ch for ch in name if ch.isalnum() or ch == "_")
    body = {
        "name": name,
        "label": "Tester",
        "description": "Test tool",
        "kind": "http",
        "params": [{"name": "id", "type": "string", "required": True}],
        "config": {"method": "GET", "url": "http://127.0.0.1:9/items/{{id}}"},
        "secrets": {"token": "tester-secret-value"},
        "requires_approval": True,
    }
    bad = await t.api.post(
        "/api/custom-tools", json={**body, "config": {"method": "GET", "url": "https://{{id}}.x.cz/"}}
    )
    t.check(bad.status_code == 400, f"a placeholder in the server part is refused ({bad.status_code})")
    tool = t.status(await t.api.post("/api/custom-tools", json=body), 201, what="create the tool")
    t.cleanup(lambda: t.api.delete(f"/api/custom-tools/{tool['id']}"))
    t.check("tester-secret-value" not in json.dumps(tool), "the secret is never returned")
    out = t.status(await t.api.post(f"/api/custom-tools/{tool['id']}/test", json={"arguments": {"id": "1"}}), 200)
    if not t.me.get("is_alpha"):
        t.check(not out["ok"] and "private" in out["result"], "a local address is refused when the tool runs")
    wrong = t.status(await t.api.post(f"/api/custom-tools/{tool['id']}/test", json={"arguments": {}}), 200)
    t.check(not wrong["ok"], "missing inputs are refused before anything runs")
    room = await t.room("Nástroje")
    lead = t.status(await t.api.get(f"/api/agents/{room['lead_agent_id']}"), 200)
    entry = {"name": f"custom:{tool['id']}"}
    got = t.status(await t.api.put(f"/api/agents/{lead['id']}", json={**lead, "tools": [entry]}), 200)
    t.check(got["tools"][0]["name"] == entry["name"], "an agent can get the tool")


@scenario("tasks", "trash", {"cs": "Archiv, koš a hromadné akce", "en": "Archive, trash and bulk actions"})
async def trash_and_bulk(t: T):
    need_rooms(t)
    room = await t.room("Koš")
    ids = []
    for i in range(3):
        body = {"room_id": room["id"], "title": t.name(f"úkol {i}")}
        task = t.status(await t.api.post("/api/tasks", json=body), 201, what="task")
        ids.append(task["id"])
        t.cleanup(
            lambda tid=task["id"]: t.api.post("/api/trash/delete", json={"items": [{"kind": "tasks", "id": tid}]})
        )
    moved = t.status(
        await t.api.post("/api/bulk", json={"kind": "tasks", "ids": ids, "action": "move", "status": "done"}), 200
    )
    t.check(len(moved["done"]) == 3, "bulk move of three tasks")
    t.status(await t.api.post("/api/bulk", json={"kind": "tasks", "ids": ids[:1], "action": "trash"}), 200)
    r = await t.api.get(f"/api/tasks/{ids[0]}")
    t.check(r.status_code == 404, "a task in the trash is gone from the board")
    in_trash = t.status(await t.api.get("/api/trash"), 200)
    t.check(any(i["id"] == ids[0] for i in in_trash["items"]), "it is listed in the trash")
    back = t.status(await t.api.post("/api/trash/restore", json={"items": [{"kind": "tasks", "id": ids[0]}]}), 200)
    t.check(back["done"] == [ids[0]], "and can be restored")
    t.status(await t.api.post("/api/bulk", json={"kind": "rooms", "ids": [room["id"]], "action": "archive"}), 200)
    conv = t.status(await t.api.post(f"/api/rooms/{room['id']}/conversations", json={}), 201)
    r = await t.api.post(f"/api/conversations/{conv['id']}/messages", json={"text": "Ahoj", "attachments": []})
    t.check(r.status_code == 409, f"an archived room takes no runs ({r.status_code})")
    t.status(await t.api.post("/api/bulk", json={"kind": "rooms", "ids": [room["id"]], "action": "unarchive"}), 200)


@scenario("rooms", "catalog", {"cs": "Sdílený katalog mezi budovami", "en": "Shared catalog across buildings"})
async def shared_catalog(t: T):
    items = t.status(await t.api.get("/api/catalog"), 200, what="catalog")
    t.check(isinstance(items, list), "the catalog is listed")
    if not t.me.get("is_alpha"):
        r = await t.api.post("/api/catalog", json={"kind": "template", "source_id": "x"})
        t.check(r.status_code == 403, f"only alpha administrators publish ({r.status_code})")
    copyable = [i for i in items if i["can_install"] and i["kind"] == "prompt"]
    if copyable:
        got = t.status(await t.api.post(f"/api/catalog/{copyable[0]['id']}/install"), 201, what="copy a prompt")
        t.check(got["kind"] == "prompt" and got["id"], "the prompt was copied into this building")


@scenario("rooms", "skills", {"cs": "Skilly agentů (knihovna, přidělení)", "en": "Agent skills (library, assigning)"})
async def agent_skills(t: T):
    lib = t.status(await t.api.get("/api/skills/builtin"), 200, what="skill library")
    t.check(any(s["name"] == "grilling" for s in lib["skills"]), "the library has the built-in skills")
    if not t.can("skills", "edit"):
        t.skip("The key's user cannot add skills (skills: edit)")
    skill = t.status(await t.api.post("/api/skills/builtin/grilling"), 201, what="add grilling")
    t.check("In Agent Studio" in skill["body"], "the built-in skill carries the Agent Studio notes")
    need_rooms(t)
    room = await t.room("Skilly")
    lead = t.status(await t.api.get(f"/api/agents/{room['lead_agent_id']}"), 200)
    t.status(await t.api.put(f"/api/agents/{lead['id']}", json={**lead, "skills": [skill["id"]]}), 200, what="assign")
    preview = t.status(await t.api.get(f"/api/agents/{lead['id']}/prompt-preview"), 200)["text"]
    t.check("- grilling:" in preview, "the agent's prompt lists the skill")
