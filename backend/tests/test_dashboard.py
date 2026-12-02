from .conftest import make_room, make_user, rule, run_message


def test_dashboard(client):
    room = make_room(client, name="Přehledový", strategy="single", lead={"name": "Bot"})
    run_message(client, room["id"], "Ahoj")
    client.post("/api/tasks", json={"room_id": room["id"], "title": "Po termínu", "due_date": "2020-01-01"})
    d = client.get("/api/dashboard").json()
    assert any(t["title"] == "Po termínu" for t in d["overdue"])
    assert any(c["room_id"] == room["id"] for c in d["recent"])
    assert d["spend"]["scope"] == "app" and d["counts"]["rooms"] >= 1
    # Somebody without access to the room sees nothing of it.
    _, other = make_user(client, [rule("rooms", "view", ["nothing"])])
    o = other.get("/api/dashboard").json()
    assert o["overdue"] == [] and o["recent"] == [] and o["spend"]["scope"] == "me"
