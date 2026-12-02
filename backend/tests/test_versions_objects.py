from .conftest import make_room, make_user, rule


def _body(room, **kw):
    keys = ("name", "description", "strategy", "config", "limits", "approvals_enabled", "kb_ids", "parent_room_id")
    return {**{k: room[k] for k in keys}, **kw}


def test_room_versions_diff_and_restore(client):
    room = make_room(client, name="Verzovaný")
    rid = room["id"]
    client.put(f"/api/rooms/{rid}", json=_body(room, description="První úprava"))
    room = client.get(f"/api/rooms/{rid}").json()
    client.put(f"/api/rooms/{rid}", json=_body(room, description="Druhá", limits={"max_cost_usd": 2}))
    rows = client.get(f"/api/rooms/{rid}/versions").json()
    assert [r["version"] for r in rows] == [3, 2, 1]
    assert set(rows[0]["changed"]) == {"description", "limits"} and rows[0]["user"]
    # Saving without a change makes no version; approval rules are not part of one.
    client.put(f"/api/rooms/{rid}", json=_body(client.get(f"/api/rooms/{rid}").json()))
    client.post(f"/api/rooms/{rid}/approval-rules", json={"tool": "write_file"})
    assert len(client.get(f"/api/rooms/{rid}/versions").json()) == 3

    detail = client.get(f"/api/rooms/{rid}/versions/3").json()
    assert detail["previous_version"] == 2 and detail["snapshot"]["description"] == "Druhá"
    assert client.get(f"/api/rooms/{rid}/versions/9").status_code == 404

    _, viewer = make_user(client, [rule("rooms", "view", [rid])])
    assert viewer.get(f"/api/rooms/{rid}/versions").status_code == 200
    assert viewer.post(f"/api/rooms/{rid}/versions/2/restore").status_code == 403

    restored = client.post(f"/api/rooms/{rid}/versions/2/restore").json()
    assert restored["description"] == "První úprava" and restored["limits"] == {}
    assert restored["config"]["approval_rules"][0]["tool"] == "write_file"  # rules stay
    rows = client.get(f"/api/rooms/{rid}/versions").json()
    assert rows[0]["version"] == 4 and rows[0]["note"] == "restored version 2"


def test_custom_tool_and_template_versions(client):
    body = {
        "name": "verzovany_nastroj",
        "kind": "python",
        "params": [],
        "config": {"code": "def run(args):\n    return 'a'"},
    }
    r = client.post("/api/custom-tools", json=body)
    assert r.status_code == 201, r.text
    tool = r.json()
    assert tool["version"] == 1
    changed = {**body, "config": {"code": "def run(args):\n    return 'b'"}}
    upd = client.put(f"/api/custom-tools/{tool['id']}", json=changed).json()
    assert upd["version"] == 2
    rows = client.get(f"/api/custom-tools/{tool['id']}/versions").json()
    assert rows[0]["changed"] == ["config"]
    back = client.post(f"/api/custom-tools/{tool['id']}/versions/1/restore").json()
    assert back["config"]["code"].endswith("'a'") and back["version"] == 3

    room = make_room(client, name="Šablonový")
    tpl = client.post("/api/templates", json={"room_id": room["id"], "name": "Moje šablona"}).json()
    assert client.get(f"/api/templates/{tpl['id']}/versions").json()[0]["version"] == 1
    # Same content: no new version.
    same = client.put(f"/api/templates/{tpl['id']}", json={"name": "Moje šablona", "description": ""}).json()
    assert same["version"] == 1
    client.put(f"/api/rooms/{room['id']}", json=_body(room, description="Nový popis týmu"))
    v2 = client.put(
        f"/api/templates/{tpl['id']}", json={"name": "Moje šablona 2", "description": "x", "room_id": room["id"]}
    ).json()
    assert v2["version"] == 2 and v2["name"] == "Moje šablona 2"
    rows = client.get(f"/api/templates/{tpl['id']}/versions").json()
    assert [r["version"] for r in rows] == [2, 1] and set(rows[0]["changed"]) == {"name", "description", "room"}
    detail = client.get(f"/api/templates/{tpl['id']}/versions/2").json()
    assert detail["previous"]["name"] == "Moje šablona"
    assert detail["snapshot"]["room"]["description"] == "Nový popis týmu"
    back = client.post(f"/api/templates/{tpl['id']}/versions/1/restore").json()
    assert back["version"] == 3 and back["name"] == "Moje šablona"
    listed = next(t for t in client.get("/api/templates").json() if t["id"] == tpl["id"])
    assert listed["version"] == 3
    assert client.get("/api/templates/builtin-x/versions").status_code == 404
