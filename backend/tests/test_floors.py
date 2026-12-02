from .conftest import make_room, make_user, rule


def test_floors(client):
    a = make_room(client, name="Obchod")
    b = make_room(client, name="Vývoj")
    first = client.post("/api/floors", json={"name": "Přízemí"})
    assert first.status_code == 201, first.text
    floor = first.json()
    assert client.post("/api/floors", json={"name": " přizemi "}).status_code == 409  # case, spaces, accents
    second = client.post("/api/floors", json={"name": "1. patro"}).json()
    assert client.put(f"/api/rooms/{a['id']}/floor", json={"floor_id": floor["id"]}).json()["floor_id"] == floor["id"]
    assert client.get(f"/api/rooms/{a['id']}").json()["floor_id"] == floor["id"]
    # A full room update without floor_id keeps the floor.
    room = client.get(f"/api/rooms/{a['id']}").json()
    body = {k: room[k] for k in ("name", "description", "strategy", "config", "limits", "approvals_enabled", "kb_ids")}
    assert client.put(f"/api/rooms/{a['id']}", json=body).json()["floor_id"] == floor["id"]
    order = client.put("/api/floors/order", json={"floor_ids": [second["id"], floor["id"]]}).json()
    assert [f["name"] for f in order] == ["1. patro", "Přízemí"]
    # Users see floors of their rooms only and cannot manage floors.
    _, user = make_user(client, [rule("rooms", "edit", [b["id"]])])
    assert user.get("/api/floors").json() == []
    assert user.post("/api/floors", json={"name": "Moje"}).status_code == 403
    assert user.put(f"/api/rooms/{b['id']}/floor", json={"floor_id": floor["id"]}).status_code == 200
    assert [f["name"] for f in user.get("/api/floors").json()] == ["Přízemí"]
    assert user.put(f"/api/rooms/{a['id']}/floor", json={"floor_id": None}).status_code == 404
    # Deleting a floor keeps its rooms.
    assert client.delete(f"/api/floors/{floor['id']}").status_code == 204
    assert client.get(f"/api/rooms/{a['id']}").json()["floor_id"] is None
