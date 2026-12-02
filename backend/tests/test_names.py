from .conftest import agent_body, make_room


def test_duplicate_names_are_refused(client):
    room = make_room(client, name="Jedinečný pokoj")
    # Case, accents and spaces do not make a different name.
    r = client.post("/api/rooms", json={"name": "  jedinecny POKOJ "})
    assert r.status_code == 409 and "already exists" in r.json()["detail"]
    other = make_room(client, name="Druhý pokoj")
    body = {k: other[k] for k in ("description", "strategy", "config", "limits", "approvals_enabled", "kb_ids")}
    assert client.put(f"/api/rooms/{other['id']}", json={**body, "name": "Jedinečný Pokoj"}).status_code == 409
    assert client.put(f"/api/rooms/{other['id']}", json={**body, "name": "Druhý pokoj"}).status_code == 200

    # Agents: unique within a room only.
    assert client.post(f"/api/rooms/{room['id']}/agents", json=agent_body("Analytik")).status_code == 201
    assert client.post(f"/api/rooms/{room['id']}/agents", json=agent_body("analytik")).status_code == 409
    assert client.post(f"/api/rooms/{other['id']}/agents", json=agent_body("Analytik")).status_code == 201

    # Open tasks: unique within a room; a done one frees the title; other rooms are fine.
    t = client.post("/api/tasks", json={"room_id": room["id"], "title": "Faktury"}).json()
    assert client.post("/api/tasks", json={"room_id": room["id"], "title": "faktury"}).status_code == 409
    batch = client.post("/api/tasks/batch", json={"room_ids": [room["id"], other["id"]], "title": "Faktury"})
    assert batch.status_code == 409
    assert client.post("/api/tasks", json={"room_id": other["id"], "title": "Faktury"}).status_code == 201
    client.post(f"/api/tasks/{t['id']}/move", json={"status": "done", "order": []})
    assert client.post("/api/tasks", json={"room_id": room["id"], "title": "Faktury"}).status_code == 201

    # Knowledge bases and roles.
    kb = {"name": "Smlouvy", "kind": "documents"}
    assert client.post("/api/kb", json=kb).status_code == 201
    assert client.post("/api/kb", json={**kb, "name": "SMLOUVY"}).status_code == 409
    assert client.post("/api/roles", json={"name": "Účetní", "rules": []}).status_code == 201
    assert client.post("/api/roles", json={"name": "ucetni", "rules": []}).status_code == 409

    # Imports and copies never fail: they get a number.
    exported = client.get(f"/api/rooms/{room['id']}/export").json()
    imported = client.post("/api/rooms/import", json={"data": exported}).json()
    assert imported["room"]["name"] == "Jedinečný pokoj (2)"
