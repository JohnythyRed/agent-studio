from datetime import UTC, datetime, timedelta

from app import trash
from app.db import SessionLocal
from app.models import Room, Task

from .conftest import finished, make_room, make_user, rule, run_message


def test_room_trash_hides_and_restores(client):
    room = make_room(client, name="Do koše", lead={"name": "Bot"})
    conv, _, _ = run_message(client, room["id"])
    task = client.post("/api/tasks", json={"room_id": room["id"], "title": "Úkol v koši"}).json()
    assert client.delete(f"/api/rooms/{room['id']}").status_code == 204
    # Gone everywhere: the room, its conversations, its tasks, search …
    assert client.get(f"/api/rooms/{room['id']}").status_code == 404
    assert all(r["id"] != room["id"] for r in client.get("/api/rooms").json())
    assert client.get(f"/api/conversations/{conv['id']}").status_code == 404
    assert all(t["id"] != task["id"] for t in client.get("/api/tasks").json())
    assert client.get(f"/api/tasks/{task['id']}").status_code == 404
    assert all(r["room_id"] != room["id"] for r in client.get("/api/stats").json()["rooms"])
    # The name is free again.
    again = client.post("/api/rooms", json={"name": "Do koše"})
    assert again.status_code == 201
    items = client.get("/api/trash").json()["items"]
    mine = next(i for i in items if i["id"] == room["id"])
    assert mine["kind"] == "rooms" and mine["expires_at"] and mine["deleted_by_name"]
    assert all(i["id"] != task["id"] for i in items)  # comes back with its room
    # Restore: renamed because the name was taken meanwhile; everything is back.
    r = client.post("/api/trash/restore", json={"items": [{"kind": "rooms", "id": room["id"]}]}).json()
    assert r["done"] == [room["id"]] and r["notes"]
    back = client.get(f"/api/rooms/{room['id']}").json()
    assert back["name"] == "Do koše (2)"
    assert client.get(f"/api/tasks/{task['id']}").status_code == 200
    assert client.get(f"/api/conversations/{conv['id']}").status_code == 200


def test_conversation_and_task_trash_and_permissions(client):
    room = make_room(client, name="Koš a práva", lead={"name": "Bot"})
    user, other = make_user(client, [rule("rooms", "use", [room["id"]])])
    conv, _, _ = run_message(other, room["id"])
    task = other.post("/api/tasks", json={"room_id": room["id"], "title": "Jeho úkol"}).json()
    admin_task = client.post("/api/tasks", json={"room_id": room["id"], "title": "Cizí úkol"}).json()
    assert other.delete(f"/api/conversations/{conv['id']}").status_code == 204
    assert other.delete(f"/api/tasks/{task['id']}").status_code == 204
    assert all(c["id"] != conv["id"] for c in other.get(f"/api/rooms/{room['id']}/conversations").json())
    mine = {i["id"] for i in other.get("/api/trash").json()["items"]}
    assert {conv["id"], task["id"]} <= mine
    # Not someone else's task; an editor sees both in the trash.
    r = other.post("/api/bulk", json={"kind": "tasks", "ids": [admin_task["id"]], "action": "trash"}).json()
    assert r["failed"][0]["error"] == "Not allowed"
    assert {conv["id"], task["id"]} <= {i["id"] for i in client.get("/api/trash").json()["items"]}
    # The title of an open task is free while it is in the trash.
    dup = other.post("/api/tasks", json={"room_id": room["id"], "title": "Jeho úkol"}).json()
    r = other.post("/api/trash/restore", json={"items": [{"kind": "tasks", "id": task["id"]}]}).json()
    assert r["done"] == [task["id"]] and "Jeho úkol (2)" in r["notes"][0]
    assert dup["id"]
    # Delete for good.
    r = other.post("/api/trash/delete", json={"items": [{"kind": "conversations", "id": conv["id"]}]}).json()
    assert r["done"] == [conv["id"]]
    assert other.post("/api/trash/restore", json={"items": [{"kind": "conversations", "id": conv["id"]}]}).json()[
        "failed"
    ]


def test_archive_blocks_runs_and_bulk(client):
    room = make_room(client, name="Archivní", lead={"name": "Bot"})
    conv = client.post(f"/api/rooms/{room['id']}/conversations", json={}).json()
    tasks = [client.post("/api/tasks", json={"room_id": room["id"], "title": f"T{i}"}).json() for i in range(3)]
    ids = [t["id"] for t in tasks]
    r = client.post("/api/bulk", json={"kind": "tasks", "ids": ids[:2], "action": "move", "status": "done"}).json()
    assert r["done"] == ids[:2]
    r = client.post("/api/bulk", json={"kind": "tasks", "ids": ids, "action": "archive"}).json()
    assert len(r["done"]) == 3
    assert all(t["id"] not in ids for t in client.get("/api/tasks").json())
    assert {t["id"] for t in client.get("/api/tasks", params={"archived": True}).json()} >= set(ids)
    client.post("/api/bulk", json={"kind": "tasks", "ids": ids[2:], "action": "unarchive"})

    assert client.post("/api/bulk", json={"kind": "rooms", "ids": [room["id"]], "action": "archive"}).json()["done"]
    assert client.get(f"/api/rooms/{room['id']}").json()["archived_at"]
    r = client.post(f"/api/conversations/{conv['id']}/messages", json={"text": "Ahoj", "attachments": []})
    assert r.status_code == 409 and "archived" in r.json()["detail"]
    assert client.post(f"/api/tasks/{ids[2]}/start").status_code == 400
    archive = client.get("/api/archive").json()["items"]
    assert any(i["id"] == room["id"] and i["kind"] == "rooms" for i in archive)
    client.post("/api/bulk", json={"kind": "rooms", "ids": [room["id"]], "action": "unarchive"})
    _, _, events = run_message(client, room["id"])
    assert finished(events)["status"] == "completed"

    floor = client.post("/api/floors", json={"name": "Hromadné patro"}).json()
    r = client.post(
        "/api/bulk", json={"kind": "rooms", "ids": [room["id"], "nope"], "action": "floor", "floor_id": floor["id"]}
    ).json()
    assert r["done"] == [room["id"]] and r["failed"][0]["id"] == "nope"


def test_purge_after_30_days(client):
    room = make_room(client, name="Starý koš")
    client.delete(f"/api/rooms/{room['id']}")
    task_room = make_room(client, name="Starý úkol")
    task = client.post("/api/tasks", json={"room_id": task_room["id"], "title": "Pryč"}).json()
    client.delete(f"/api/tasks/{task['id']}")
    with SessionLocal() as db:
        assert trash.purge(db, now=datetime.now(UTC) + timedelta(days=29)) == 0
        assert trash.purge(db, now=datetime.now(UTC) + timedelta(days=31)) >= 2
        assert db.get(Room, room["id"]) is None and db.get(Task, task["id"]) is None


def test_my_conversations_across_rooms(client):
    a = make_room(client, name="Chaty A", lead={"name": "Bot"})
    b = make_room(client, name="Chaty B", lead={"name": "Bot"})
    user, other = make_user(client, [rule("rooms", "use", [a["id"]])])
    mine, _, _ = run_message(other, a["id"])
    admin_conv, _, _ = run_message(client, b["id"])
    got = other.get("/api/conversations").json()
    assert [c["id"] for c in got] == [mine["id"]] and got[0]["room_name"] == "Chaty A"  # only own, only allowed
    assert admin_conv["id"] in {c["id"] for c in client.get("/api/conversations").json()}
    assert other.delete(f"/api/conversations/{mine['id']}").status_code == 204
    assert other.get("/api/conversations").json() == []  # trashed ones are gone
