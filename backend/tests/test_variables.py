from datetime import UTC, datetime

from app.db import SessionLocal
from app.engine.runner import build_runtime
from app.models import Agent, Message

from .conftest import make_room
from .test_tasks import wait_status


def _room_body(room, **config):
    return {k: v for k, v in room.items() if k not in ("lead", "members")} | {"config": {**room["config"], **config}}


def test_room_variables_in_prompts_and_tasks(client):
    parent = make_room(client, name="Firma")
    r = client.put(
        f"/api/rooms/{parent['id']}",
        json=_room_body(parent, variables=[{"name": "client", "value": "ACME"}, {"name": "tone", "value": "vlídně"}]),
    )
    assert r.status_code == 200, r.text
    child = make_room(client, name="Pobočka", parent_room_id=parent["id"], lead={"name": "Bot"})
    own = [{"name": "tone", "value": "stručně"}]
    r = client.put(f"/api/rooms/{child['id']}", json=_room_body(child, variables=own))
    assert r.status_code == 200, r.text
    lead = child["lead"]
    prompt = "Pracuješ pro {{client}} v pokoji {{room}}, piš {{ tone }}. Dnes je {{date}}. {{unknown}}"
    assert client.put(f"/api/agents/{lead['id']}", json={**lead, "system_prompt": prompt}).status_code == 200

    with SessionLocal() as db:
        system = build_runtime(db, db.get(Agent, lead["id"]), None).system_prompt
    today = datetime.now(UTC).date().isoformat()
    # Inherited from the parent, overridden by the room itself, built-ins; unknown names stay.
    assert system == f"Pracuješ pro ACME v pokoji {child['name']}, piš stručně. Dnes je {today}. {{{{unknown}}}}"
    preview = client.get(f"/api/agents/{lead['id']}/prompt-preview").json()
    assert preview["text"] == system and preview["unknown"] == ["unknown"]
    values = {v["name"]: v for v in client.get(f"/api/rooms/{child['id']}/variables").json()}
    assert values["client"]["room_id"] == parent["id"] and values["tone"]["value"] == "stručně"
    assert values["date"]["builtin"]

    # Tasks get the current values when they start.
    task = client.post(
        "/api/tasks", json={"room_id": child["id"], "title": "Report pro {{client}}", "description": "Piš {{tone}}."}
    ).json()
    started = client.post(f"/api/tasks/{task['id']}/start")
    assert started.status_code == 202, started.text
    done = wait_status(client, task["id"], ("review",))
    with SessionLocal() as db:
        first = db.query(Message).filter_by(conversation_id=done["conversation_id"], role="user").first()
        assert "Report pro ACME" in first.content and "Piš stručně." in first.content

    # Validation.
    for bad in ([{"name": "1x", "value": ""}], [{"name": "date", "value": ""}], [{"name": "a"}, {"name": "A"}]):
        r = client.put(f"/api/rooms/{child['id']}", json=_room_body(child, variables=bad))
        assert r.status_code == 400, bad


def test_task_templates(client):
    room = make_room(client, name="Šablony")
    template = {
        "name": "Článek",
        "title": "Článek: {{topic}}",
        "body": "Napiš článek o {{topic}} pro {{client}}.",
        "priority": "high",
        "labels": ["obsah"],
        "due_in_days": 3,
        "fields": [
            {"key": "topic", "label": "Téma", "type": "text", "required": True},
            {"key": "length", "label": "Délka", "type": "select", "options": ["krátký", "dlouhý"], "default": "krátký"},
            {"key": "words", "label": "Počet slov", "type": "number"},
        ],
    }
    r = client.put(f"/api/rooms/{room['id']}", json=_room_body(room, task_templates=[template]))
    assert r.status_code == 200, r.text
    saved = r.json()["config"]["task_templates"][0]
    assert saved["id"] and saved["fields"][1]["options"] == ["krátký", "dlouhý"]

    base = {"room_id": room["id"], "template_id": saved["id"]}
    missing = client.post("/api/tasks/from-template", json={**base, "values": {}})
    assert missing.status_code == 400 and "Téma" in missing.json()["detail"]
    bad = client.post("/api/tasks/from-template", json={**base, "values": {"topic": "AI", "length": "obří"}})
    assert bad.status_code == 400
    nan = client.post("/api/tasks/from-template", json={**base, "values": {"topic": "AI", "words": "hodně"}})
    assert nan.status_code == 400

    r = client.post("/api/tasks/from-template", json={**base, "values": {"topic": "AI", "words": "800"}})
    assert r.status_code == 201, r.text
    task = r.json()
    assert task["title"] == "Článek: AI" and task["priority"] == "high" and task["labels"] == ["obsah"]
    # Room variables stay for the run; fields the text does not mention are listed below it.
    assert task["description"].startswith("Napiš článek o AI pro {{client}}.")
    assert "- Délka: krátký" in task["description"] and "- Počet slov: 800" in task["description"]
    assert task["due_date"] and task["template"]["name"] == "Článek"

    for broken in (
        {**template, "fields": [{"key": "x", "type": "select"}]},
        {**template, "title": ""},
        {**template, "fields": [{"key": "a"}, {"key": "a"}]},
    ):
        r = client.put(f"/api/rooms/{room['id']}", json=_room_body(room, task_templates=[broken]))
        assert r.status_code == 400, broken
    dup = client.put(f"/api/rooms/{room['id']}", json=_room_body(room, task_templates=[template, template]))
    assert dup.status_code == 400
