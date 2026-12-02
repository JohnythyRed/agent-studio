from fastapi.testclient import TestClient

from .conftest import agent_body, make_room, make_user, rule


def _building(client, name, **kw):
    r = client.post("/api/alpha/buildings", json={"name": name, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def test_buildings_are_separate(client):
    b = _building(client, "Obchod a prodej")
    assert b["slug"] == "obchod-a-prodej" and b["prefix"] == "/b/obchod-a-prodej" and not b["trusted"]
    base = b["prefix"]
    # The alpha admin (this client) became its administrator; the building starts empty.
    assert client.get(f"{base}/api/rooms").json() == []
    room = client.post(f"{base}/api/rooms", json={"name": "Jen v obchodě"}).json()
    assert room["name"] == "Jen v obchodě"
    assert all(r["id"] != room["id"] for r in client.get("/api/rooms").json())  # the main building
    assert client.get(f"/api/rooms/{room['id']}").status_code == 404
    assert client.get(f"{base}/api/rooms/{room['id']}").status_code == 200
    # Same names may exist in different buildings.
    main_room = make_room(client, name="Sdílený název")
    assert client.post(f"{base}/api/rooms", json={"name": main_room["name"]}).status_code == 201
    # Unknown building
    assert client.get("/b/nic-takoveho/api/rooms").status_code == 404

    # A member of the main building has no access until added.
    user, other = make_user(client, [rule("rooms", "view")])
    r = other.get(f"{base}/api/rooms")
    assert r.status_code == 403 and r.json()["detail"] == "no_building_access"
    status = other.get("/api/auth/status").json()
    assert [x["slug"] for x in status["account"]["buildings"]] == ["hlavni"]
    assert other.get("/api/alpha/overview").status_code == 403
    added = client.post(f"/api/alpha/buildings/{b['id']}/members", json={"account_id": user["id"], "role_id": "reader"})
    assert added.status_code == 201, added.text
    assert other.get(f"{base}/api/rooms").status_code == 200
    assert {x["slug"] for x in other.get("/api/auth/status").json()["account"]["buildings"]} == {"hlavni", b["slug"]}

    # API keys belong to one building.
    token = client.post(f"{base}/api/me/tokens", json={"name": "obchod"}).json()["token"]
    bare = TestClient(client.app)
    headers = {"Authorization": f"Bearer {token}"}
    assert bare.get(f"{base}/api/rooms", headers=headers).status_code == 200
    assert bare.get("/api/rooms", headers=headers).status_code == 401

    # Untrusted building: nothing that runs on the server.
    stdio = {"name": "cmd", "transport": "stdio", "command": "echo", "args": []}
    assert client.post(f"{base}/api/mcp", json=stdio).status_code == 201  # the alpha admin may
    local, local_admin = make_user(client, [], is_admin_role=True)
    client.post(f"/api/alpha/buildings/{b['id']}/members", json={"account_id": local["id"], "role_id": "admin"})
    r = local_admin.post(f"{base}/api/mcp", json={**stdio, "name": "cmd2"})
    assert r.status_code == 403
    assert local_admin.post("/api/mcp", json={**stdio, "name": "cmd3"}).status_code == 201  # main is trusted

    # Alpha's own entries are recorded.
    audit = client.get("/api/alpha/audit").json()
    assert any(e["action"] == "building:create" and e["building_id"] == b["id"] for e in audit)


def test_building_limits_and_delete(client):
    b = _building(client, "Malá", limits={"max_rooms": 1})
    base = b["prefix"]
    assert client.post(f"{base}/api/rooms", json={"name": "První"}).status_code == 201
    r = client.post(f"{base}/api/rooms", json={"name": "Druhý"})
    assert r.status_code == 400 and "at most 1" in r.json()["detail"]
    room = client.get(f"{base}/api/rooms").json()[0]
    assert client.post(f"{base}/api/rooms/{room['id']}/agents", json=agent_body("Pomocník")).status_code == 201
    over = client.get("/api/alpha/overview").json()
    mine = next(x for x in over["buildings"] if x["id"] == b["id"])
    assert mine["stats"]["rooms"] == 1 and mine["limits"] == {"max_rooms": 1}
    # Archive: only alpha may enter; delete needs the address as confirmation.
    put = {"name": "Malá", "status": "archived", "limits": {"max_rooms": 1}}
    assert client.put(f"/api/alpha/buildings/{b['id']}", json=put).json()["status"] == "archived"
    assert client.delete(f"/api/alpha/buildings/{b['id']}").status_code == 400
    assert client.delete(f"/api/alpha/buildings/{b['id']}?confirm={b['slug']}").status_code == 204
    assert client.get(f"{base}/api/rooms").status_code == 404
    main = next(x for x in over["buildings"] if x["is_main"])
    assert client.delete(f"/api/alpha/buildings/{main['id']}?confirm=hlavni").status_code == 400
