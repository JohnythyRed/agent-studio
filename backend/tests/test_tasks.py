import time

from app.engine.runner import manager

from .conftest import make_room, make_user, rule


def wait_status(client, task_id, statuses, timeout=15):
    deadline = time.time() + timeout
    while time.time() < deadline:
        task = client.get(f"/api/tasks/{task_id}").json()
        if task["status"] in statuses and not manager.active.get(task.get("run_id") or ""):
            return task
        time.sleep(0.1)
    raise AssertionError(f"task stayed {task['status']}")


def test_task_flow(client):
    room = make_room(client, name="Úkolový", strategy="single", lead={"name": "Bot"})
    bad = client.post("/api/tasks", json={"room_id": room["id"], "title": "X", "status": "nope"})
    assert bad.status_code == 422
    t = client.post(
        "/api/tasks",
        json={
            "room_id": room["id"],
            "title": "Připrav nabídku",
            "description": "Pro firmu X",
            "priority": "high",
            "labels": ["obchod", " obchod "],
            "due_date": "2026-12-01",
        },
    ).json()
    assert t["status"] == "backlog" and t["labels"] == ["obchod"] and t["room_name"] == "Úkolový"

    started = client.post(f"/api/tasks/{t['id']}/start").json()
    assert started["run_id"]
    done = wait_status(client, t["id"], ("review",))
    assert "Připrav nabídku" in done["result"] and done["conversation_id"]
    conv = client.get(f"/api/conversations/{done['conversation_id']}").json()
    assert "<task>" in conv["messages"][0]["content"] and "Due: 2026-12-01" in conv["messages"][0]["content"]
    assert conv["runs"][0]["trigger"]["kind"] == "task"

    # Returned with feedback: runs again in the same conversation.
    assert client.post(f"/api/tasks/{t['id']}/review", json={"approve": False}).status_code == 400
    r = client.post(f"/api/tasks/{t['id']}/review", json={"approve": False, "feedback": "Přidej ceník"}).json()
    assert r["run_id"]
    again = wait_status(client, t["id"], ("review",))
    conv = client.get(f"/api/conversations/{again['conversation_id']}").json()
    assert len(conv["runs"]) == 2 and "Přidej ceník" in conv["messages"][2]["content"]
    final = client.post(f"/api/tasks/{t['id']}/review", json={"approve": True}).json()
    assert final["status"] == "done" and final["done_at"]
    detail = client.get(f"/api/tasks/{t['id']}").json()
    assert [c["kind"] for c in detail["comments"]].count("user") == 2

    # Filters.
    assert [x["id"] for x in client.get("/api/tasks", params={"room_id": room["id"], "label": "obchod"}).json()] == [
        t["id"]
    ]
    assert client.get("/api/tasks", params={"room_id": room["id"], "include_done": False}).json() == []
    assert client.get("/api/tasks", params={"q": "nabídku"}).json()


def test_auto_start_and_agent_tools(client):
    room = make_room(
        client, name="Samostatný", strategy="single", lead={"name": "Plánovač", "tools": [{"name": "task_create"}]}
    )
    client.put(f"/api/rooms/{room['id']}", json={**room, "config": {"tasks": {"auto_start": True}}})
    low = client.post("/api/tasks", json={"room_id": room["id"], "title": "Nedůležité", "priority": "low"}).json()
    urgent = client.post(
        "/api/tasks", json={"room_id": room["id"], "title": "Hoří", "priority": "urgent", "needs_review": False}
    ).json()
    from app import tasks

    started = client.portal.call(tasks.pick_up)
    assert len(started) == 1
    first = wait_status(client, urgent["id"], ("done",))
    assert first["status"] == "done"  # no review needed
    # The agent (task_create in its tools) planned more work while doing it.
    titles = [x["title"] for x in client.get("/api/tasks", params={"room_id": room["id"]}).json()]
    assert len(titles) >= 3 and low["id"]


def test_task_permissions(client):
    room = make_room(client, name="Hlídaný", strategy="single", lead={"name": "Bot"})
    other = make_room(client, name="Tajný", strategy="single", lead={"name": "Bot"})
    secret = client.post("/api/tasks", json={"room_id": other["id"], "title": "Tajný úkol"}).json()
    mine = client.post("/api/tasks", json={"room_id": room["id"], "title": "Admina"}).json()
    _, viewer = make_user(client, [rule("rooms", "view", [room["id"]])])
    _, user = make_user(client, [rule("rooms", "use", [room["id"]])])
    ids = [x["id"] for x in viewer.get("/api/tasks").json()]
    assert mine["id"] in ids and secret["id"] not in ids
    assert viewer.get(f"/api/tasks/{secret['id']}").status_code == 404
    assert viewer.post("/api/tasks", json={"room_id": room["id"], "title": "x"}).status_code == 403
    assert user.post("/api/tasks", json={"room_id": other["id"], "title": "x"}).status_code == 404
    own = user.post("/api/tasks", json={"room_id": room["id"], "title": "Moje"}).json()
    assert user.put(f"/api/tasks/{own['id']}", json={**own, "title": "Moje 2"}).json()["title"] == "Moje 2"
    assert user.put(f"/api/tasks/{mine['id']}", json={**mine, "title": "hack"}).status_code == 403
    assert user.post(f"/api/tasks/{mine['id']}/move", json={"status": "done"}).status_code == 403
    assert user.delete(f"/api/tasks/{own['id']}").status_code == 204


def test_tasks_for_several_rooms(client):
    a = make_room(client, name="Sklad A", strategy="single", lead={"name": "Bot"})
    b = make_room(client, name="Sklad B", strategy="single", lead={"name": "Bot"})
    made = client.post("/api/tasks/batch", json={"room_ids": [a["id"], b["id"]], "title": "Inventura"})
    assert made.status_code == 201, made.text
    assert sorted(t["room_name"] for t in made.json()) == ["Sklad A", "Sklad B"]
    listed = client.get("/api/tasks", params={"room_id": f"{a['id']},{b['id']}"}).json()
    assert len([t for t in listed if t["title"] == "Inventura"]) == 2
    both = {"room_ids": [a["id"]], "all_rooms": True, "title": "x"}
    assert client.post("/api/tasks/batch", json=both).status_code == 400
    # "all" = every room the user can use, and nothing else.
    _, user = make_user(client, [rule("rooms", "use", [a["id"]]), rule("rooms", "view", [b["id"]])])
    every = user.post("/api/tasks/batch", json={"all_rooms": True, "title": "Pro všechny"}).json()
    assert [t["room_id"] for t in every] == [a["id"]]
    assert user.post("/api/tasks/batch", json={"room_ids": [a["id"], b["id"]], "title": "x"}).status_code == 403


def test_postpone_keeps_history(client):
    room = make_room(client, name="Termíny", strategy="single", lead={"name": "Bot"})
    _, user = make_user(client, [rule("rooms", "edit", [room["id"]])])
    task = user.post("/api/tasks", json={"room_id": room["id"], "title": "Smlouva", "due_date": "2026-11-01"}).json()
    r = user.post(f"/api/tasks/{task['id']}/postpone", json={"due_date": "2026-11-10", "reason": "čekáme na podpis"})
    assert r.status_code == 200, r.text
    r = user.post(f"/api/tasks/{task['id']}/postpone", json={"due_date": "2026-11-20"}).json()
    assert r["due_date"] == "2026-11-20"
    assert [h["due_date"] for h in r["due_history"]] == ["2026-11-01", "2026-11-10"]
    assert r["due_history"][0]["reason"] == "čekáme na podpis"
    # Editing the date also keeps the old one; only admins can remove entries, even room editors cannot.
    r = user.put(f"/api/tasks/{task['id']}", json={**r, "due_date": "2026-12-01"}).json()
    assert [h["due_date"] for h in r["due_history"]] == ["2026-11-01", "2026-11-10", "2026-11-20"]
    trimmed = {**r, "due_history": r["due_history"][1:]}
    assert user.put(f"/api/tasks/{task['id']}", json=trimmed).status_code == 403
    forged = {**r, "due_history": [*r["due_history"], {"due_date": "2020-01-01", "at": "x"}]}
    assert client.put(f"/api/tasks/{task['id']}", json=forged).status_code == 400
    r = client.put(f"/api/tasks/{task['id']}", json=trimmed).json()
    assert [h["due_date"] for h in r["due_history"]] == ["2026-11-10", "2026-11-20"]
    assert client.get(f"/api/tasks/{task['id']}").json()["can_remove_due_history"] is True
    assert user.get(f"/api/tasks/{task['id']}").json()["can_remove_due_history"] is False
    nodue = user.post("/api/tasks", json={"room_id": room["id"], "title": "Bez termínu"}).json()
    assert user.post(f"/api/tasks/{nodue['id']}/postpone", json={"due_date": "2026-11-01"}).status_code == 400
