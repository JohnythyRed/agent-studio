from datetime import UTC, date, datetime, timedelta

from app.db import SessionLocal
from app.models import Message
from app.tasks import next_due

from .conftest import make_room, make_user, rule
from .test_tasks import wait_status


def test_next_due():
    today = date(2026, 1, 10)
    assert next_due({"freq": "daily", "interval": 2}, date(2026, 1, 10), today) == date(2026, 1, 12)
    assert next_due({"freq": "weekly", "interval": 1}, None, today) == date(2026, 1, 17)
    assert next_due({"freq": "monthly", "interval": 1}, date(2026, 1, 31), today) == date(2026, 2, 28)
    assert next_due({"freq": "yearly", "interval": 1}, date(2024, 2, 29), today) == date(2026, 2, 28)
    # A late completion does not leave occurrences in the past.
    assert next_due({"freq": "daily", "interval": 1}, date(2025, 12, 1), today) == today


def test_checklist_and_recurrence(client):
    room = make_room(client, name="Opakované", lead={"name": "Bot"})
    due = (datetime.now(UTC).date() + timedelta(days=1)).isoformat()
    body = {
        "room_id": room["id"],
        "title": "Týdenní report",
        "due_date": due,
        "checklist": ["Sesbírat čísla", {"text": "Graf"}, {"text": "  "}],
        "recurrence": {"freq": "weekly", "interval": 1},
    }
    r = client.post("/api/tasks", json=body)
    assert r.status_code == 201, r.text
    task = r.json()
    assert [i["text"] for i in task["checklist"]] == ["Sesbírat čísla", "Graf"]
    item = task["checklist"][0]["id"]
    ticked = client.post(f"/api/tasks/{task['id']}/checklist/{item}", json={"done": True}).json()
    assert ticked["checklist"][0]["done"] and ticked["checklist"][0]["by"]
    # A PUT without the new fields keeps them.
    keep = {k: task[k] for k in ("room_id", "title", "description", "status", "priority", "labels", "due_date")}
    kept = client.put(f"/api/tasks/{task['id']}", json={**keep, "description": "x"}).json()
    assert len(kept["checklist"]) == 2 and kept["recurrence"]["freq"] == "weekly"
    # The run sees the checklist.
    client.post(f"/api/tasks/{task['id']}/start")
    done = wait_status(client, task["id"], ("review",))
    with SessionLocal() as db:
        first = db.query(Message).filter_by(conversation_id=done["conversation_id"], role="user").first()
        assert "- [x] Sesbírat čísla" in first.content and "- [ ] Graf" in first.content
    # Approving it creates the next occurrence with a fresh checklist.
    client.post(f"/api/tasks/{task['id']}/review", json={"approve": True})
    old = client.get(f"/api/tasks/{task['id']}").json()
    assert old["status"] == "done" and old["done_at"] and old["recurrence"]["next_id"]
    nxt = client.get(f"/api/tasks/{old['recurrence']['next_id']}").json()
    assert nxt["status"] == "backlog" and nxt["series_id"] == task["id"] == old["series_id"]
    assert nxt["due_date"] == (date.fromisoformat(due) + timedelta(days=7)).isoformat()
    assert not any(i["done"] for i in nxt["checklist"]) and nxt["recurrence"]["freq"] == "weekly"
    # Moving it back and forth does not spawn another one.
    client.post(f"/api/tasks/{task['id']}/move", json={"status": "backlog", "order": []})
    client.post(f"/api/tasks/{task['id']}/move", json={"status": "done", "order": []})
    series = [t for t in client.get("/api/tasks").json() if t["series_id"] == task["id"]]
    assert len(series) == 2
    # Ending the series: until in the past → nothing more.
    until = {**keep, "recurrence": {"freq": "daily", "until": "2020-01-01"}, "status": "done"}
    client.put(f"/api/tasks/{nxt['id']}", json={**until, "title": nxt["title"], "due_date": nxt["due_date"]})
    assert len([t for t in client.get("/api/tasks").json() if t["series_id"] == task["id"]]) == 2
    bad = client.put(f"/api/tasks/{nxt['id']}", json={**keep, "recurrence": {"freq": "hourly"}})
    assert bad.status_code == 400


def test_dependencies_across_rooms(client):
    research = make_room(client, name="Rešerše", lead={"name": "Bot"})
    writing = make_room(client, name="Psaní", lead={"name": "Bot"})
    first = client.post("/api/tasks", json={"room_id": research["id"], "title": "Najdi zdroje"}).json()
    second = client.post(
        "/api/tasks", json={"room_id": writing["id"], "title": "Napiš článek", "depends_on": [first["id"]]}
    ).json()
    assert second["blocked"] and second["dependencies"][0]["room_name"] == research["name"]
    listed = {t["id"]: t for t in client.get("/api/tasks").json()}
    assert listed[second["id"]]["blocked"] and not listed[first["id"]]["blocked"]
    assert client.get(f"/api/tasks/{first['id']}").json()["dependents"][0]["id"] == second["id"]
    r = client.post(f"/api/tasks/{second['id']}/start")
    assert r.status_code == 400 and "Najdi zdroje" in r.json()["detail"]
    # No cycles.
    keep = {k: first[k] for k in ("room_id", "title", "description", "status", "priority", "labels", "due_date")}
    cyc = client.put(f"/api/tasks/{first['id']}", json={**keep, "depends_on": [second["id"]]})
    assert cyc.status_code == 400
    # Once the first is done, the second starts and sees its result.
    client.post(f"/api/tasks/{first['id']}/start")
    wait_status(client, first["id"], ("review",))
    client.post(f"/api/tasks/{first['id']}/review", json={"approve": True})
    assert not client.get(f"/api/tasks/{second['id']}").json()["blocked"]
    assert client.post(f"/api/tasks/{second['id']}/start").status_code == 202
    done = wait_status(client, second["id"], ("review",))
    with SessionLocal() as db:
        msg = db.query(Message).filter_by(conversation_id=done["conversation_id"], role="user").first()
        assert '<previous_task title="Najdi zdroje">' in msg.content
    # Someone who cannot see the research room cannot wait for its tasks and sees them hidden.
    _, writer = make_user(client, [rule("rooms", "use", [writing["id"]])])
    own = writer.post("/api/tasks", json={"room_id": writing["id"], "title": "Moje", "depends_on": [first["id"]]})
    assert own.status_code == 400
    seen = writer.get(f"/api/tasks/{second['id']}").json()
    assert seen["dependencies"][0]["hidden"] and seen["dependencies"][0]["title"] is None
