from .conftest import make_room, make_user, rule


def test_pinned_recent_and_sorting(client):
    a = make_room(client, name="Oblíbený")
    b = make_room(client, name="Druhý oblíbený")
    conv = client.post(f"/api/rooms/{a['id']}/conversations", json={"title": "Plán"}).json()
    prefs = client.put("/api/me/ui", json={"pinned_rooms": [a["id"], b["id"], a["id"]]}).json()
    assert [r["id"] for r in prefs["pinned_rooms"]] == [a["id"], b["id"]]
    assert client.put("/api/me/ui", json={"pinned_rooms": ["nope"]}).status_code == 400
    for kind, item in (("room", a["id"]), ("conversation", conv["id"]), ("room", b["id"]), ("room", a["id"])):
        assert client.post("/api/me/ui/recent", json={"kind": kind, "id": item}).status_code == 200
    recent = client.get("/api/me/ui").json()["recent"]
    assert [r["id"] for r in recent[:3]] == [a["id"], b["id"], conv["id"]]
    assert recent[2]["name"] == "Plán" and recent[2]["room_name"] == a["name"]
    # Menu and sorting.
    prefs = client.put(
        "/api/me/ui", json={"nav_order": ["/tasks", "/rooms"], "nav_hidden": ["/compare"], "sort": {"rooms": "az"}}
    ).json()
    assert prefs["nav_order"] == ["/tasks", "/rooms"] and prefs["sort"] == {"rooms": "az"}
    assert client.put("/api/me/ui", json={"sort": {"rooms": "random"}}).status_code == 400
    # Trashed rooms drop out; others' prefs are their own.
    client.delete(f"/api/rooms/{b['id']}")
    prefs = client.get("/api/me/ui").json()
    assert [r["id"] for r in prefs["pinned_rooms"]] == [a["id"]] and all(r["id"] != b["id"] for r in prefs["recent"])
    _, other = make_user(client, [rule("rooms", "view", [a["id"]])])
    assert other.get("/api/me/ui").json()["pinned_rooms"] == []
    assert other.post("/api/me/ui/recent", json={"kind": "conversation", "id": conv["id"]}).status_code == 404
    # Not recorded in the activity log.
    log = client.get("/api/audit").json()["items"]
    assert not any("/api/me/ui" in (e.get("route") or "") for e in log)


def test_theme_follows_the_account_across_buildings(client):
    assert client.get("/api/me/ui").json()["theme"] == "auto"
    assert client.put("/api/me/ui", json={"theme": "neon"}).status_code == 422
    assert client.put("/api/me/ui", json={"theme": "vip"}).json()["theme"] == "vip"
    b = client.post("/api/alpha/buildings", json={"name": "Motiv jinde"}).json()
    assert client.get(f"{b['prefix']}/api/me/ui").json()["theme"] == "vip"
    assert client.get("/api/auth/status").json()["account"]["theme"] == "vip"
    client.put(f"{b['prefix']}/api/me/ui", json={"theme": "auto"})
    assert client.get("/api/me/ui").json()["theme"] == "auto"


def test_menu_position_and_rail(client):
    out = client.get("/api/me/ui").json()
    assert out["nav_position"] == "left" and out["nav_rail"] is False
    assert client.put("/api/me/ui", json={"nav_position": "middle"}).status_code == 422
    out = client.put("/api/me/ui", json={"nav_position": "bottom", "nav_rail": True, "page_align": "left"}).json()
    assert out["page_align"] == "left"
    assert out["nav_position"] == "bottom" and out["nav_rail"] is True
    client.put("/api/me/ui", json={"nav_position": "left", "nav_rail": False})
