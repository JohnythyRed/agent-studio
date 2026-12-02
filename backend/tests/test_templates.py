from .conftest import finished, make_room, run_message


def test_export_import_roundtrip(client):
    kb = client.post("/api/kb", json={"name": "Ceník", "kind": "documents"}).json()
    room = make_room(
        client,
        name="Originál",
        strategy="manager",
        kb_ids=[kb["id"]],
        members=[{"name": "Writer", "tools": [{"name": "write_file"}]}, {"name": "Critic"}],
    )
    key = client.post(
        "/api/credentials",
        json={"provider": "mock", "label": "tajny", "secret": "sk-secret-123456", "room_id": room["id"]},
    ).json()
    lead = client.put(
        f"/api/agents/{room['lead_agent_id']}",
        json={**room["lead"], "name": "Šéf", "provider": "mock", "model": "demo", "credential_id": key["id"]},
    )
    assert lead.status_code == 200, lead.text
    critic = room["members"][1]
    room = client.put(
        f"/api/rooms/{room['id']}",
        json={**room, "config": {"review": {"enabled": True, "critic_agent_id": critic["id"], "max_rounds": 2}}},
    ).json()

    r = client.get(f"/api/rooms/{room['id']}/export")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    data = r.json()
    text = r.text
    assert "sk-secret" not in text and key["id"] not in text and critic["id"] not in text
    assert data["room"]["knowledge_bases"] == ["Ceník"]
    assert data["room"]["config"]["review"]["critic"] == 2

    data["agents"][1]["tools"].append({"name": "gone_tool"})  # e.g. a plugin missing on this machine
    res = client.post("/api/rooms/import", json={"data": data, "name": "Kopie"})
    assert res.status_code == 201, res.text
    new = res.json()["room"]
    assert new["name"] == "Kopie" and new["kb_ids"] == [kb["id"]] and new["strategy"] == "manager"
    assert [a["name"] for a in new["agents"]] == ["Šéf", "Writer", "Critic"]
    assert new["agents"][0]["is_lead"]
    new_critic = next(a for a in new["agents"] if a["name"] == "Critic")
    assert new["config"]["review"] == {"enabled": True, "critic_agent_id": new_critic["id"], "max_rounds": 2}
    lead = client.get(f"/api/agents/{new['lead_agent_id']}").json()
    assert lead["credential_id"] is None  # keys never travel with the export
    writer = client.get(f"/api/agents/{new['agents'][1]['id']}").json()
    assert [t["name"] for t in writer["tools"]] == ["write_file"]  # unknown tools dropped
    assert any("gone_tool" in w for w in res.json()["warnings"])

    assert client.post("/api/rooms/import", json={"data": {"format": "x"}}).status_code == 400


def test_builtin_and_saved_templates(client):
    builtin = client.get("/api/templates?lang=cs").json()
    ids = [t["id"] for t in builtin if t["builtin"]]
    assert {"builtin-research", "builtin-dev", "builtin-content", "builtin-brainstorm"} <= set(ids)
    en = {t["id"]: t["name"] for t in client.get("/api/templates?lang=en").json()}
    assert en["builtin-research"] == "Research & report"

    res = client.post("/api/templates/builtin-research/rooms", json={"lang": "cs"}).json()
    room = res["room"]
    assert len(room["agents"]) == 4 and room["config"]["review"]["enabled"]
    assert room["config"]["review"]["critic_agent_id"] == room["agents"][3]["id"]
    # Template agents take the room's default model.
    assert all(a["provider"] == room["default_model"]["provider"] for a in room["agents"])

    saved = client.post("/api/templates", json={"room_id": room["id"], "name": "Můj tým"}).json()
    assert saved["builtin"] is False and len(saved["agents"]) == 4
    assert saved["id"] in [t["id"] for t in client.get("/api/templates").json()]
    child = client.post(
        f"/api/templates/{saved['id']}/rooms", json={"name": "Z mé šablony", "parent_room_id": room["id"]}
    ).json()["room"]
    assert child["name"] == "Z mé šablony" and child["parent_room_id"] == room["id"]
    assert client.delete(f"/api/templates/{saved['id']}").status_code == 204
    assert client.delete("/api/templates/builtin-dev").status_code == 404
    assert client.post("/api/templates/not-a-template/rooms", json={}).status_code == 404


def test_template_room_runs(client):
    room = client.post("/api/templates/builtin-brainstorm/rooms", json={"lang": "cs"}).json()["room"]
    for a in room["agents"]:
        agent = client.get(f"/api/agents/{a['id']}").json()
        client.put(f"/api/agents/{a['id']}", json={**agent, "provider": "mock", "model": "demo"})
    _, _, events = run_message(client, room["id"], "Jak oživit kavárnu?")
    assert finished(events)["status"] == "completed"


def test_export_filename(client):
    room = make_room(client, name="Výzkum a export")
    cd = client.get(f"/api/rooms/{room['id']}/export").headers["content-disposition"]
    assert 'filename="Vyzkum-a-export.room.json"' in cd and "filename*=UTF-8''V%C3%BDzkum-a-export.room.json" in cd


def test_workflow_travels_with_export_and_template(client):
    room = make_room(client, name="Graf", strategy="workflow", members=[{"name": "Writer"}, {"name": "Judge"}])
    writer, judge = room["members"]
    workflow = {
        "nodes": [
            {"id": "s", "type": "start"},
            {"id": "w", "type": "agent", "data": {"agent_id": writer["id"], "prompt": "Write: {{input}}"}},
            {"id": "c", "type": "condition", "data": {"mode": "agent", "agent_id": judge["id"], "value": "Good?"}},
            {"id": "a", "type": "approval", "data": {"question": "OK?"}},
            {"id": "e", "type": "end"},
        ],
        "edges": [
            {"source": "s", "target": "w"},
            {"source": "w", "target": "c"},
            {"source": "c", "target": "a", "branch": "true"},
            {"source": "c", "target": "e", "branch": "false"},
            {"source": "a", "target": "e", "branch": "true"},
        ],
    }
    res = client.put(f"/api/rooms/{room['id']}", json={**room, "config": {"workflow": workflow}})
    assert res.status_code == 200, res.text

    exported = client.get(f"/api/rooms/{room['id']}/export")
    assert writer["id"] not in exported.text and judge["id"] not in exported.text
    data = exported.json()
    steps = {n["id"]: n["data"] for n in data["room"]["config"]["workflow"]["nodes"]}
    assert steps["w"]["agent"] == 1 and steps["c"]["agent"] == 2 and "agent_id" not in steps["w"]

    res = client.post("/api/rooms/import", json={"data": data, "name": "Kopie grafu"})
    assert res.status_code == 201 and res.json()["warnings"] == [], res.text
    new = res.json()["room"]
    ids = {a["name"]: a["id"] for a in new["agents"]}
    steps = {n["id"]: n["data"] for n in new["config"]["workflow"]["nodes"]}
    assert steps["w"]["agent_id"] == ids["Writer"] and steps["c"]["agent_id"] == ids["Judge"]
    assert len(new["config"]["workflow"]["edges"]) == 5

    # The same through a saved template.
    saved = client.post("/api/templates", json={"room_id": room["id"], "name": "Graf"}).json()
    made = client.post(f"/api/templates/{saved['id']}/rooms", json={}).json()
    ids = {a["name"]: a["id"] for a in made["room"]["agents"]}
    steps = {n["id"]: n["data"] for n in made["room"]["config"]["workflow"]["nodes"]}
    assert made["warnings"] == [] and steps["w"]["agent_id"] == ids["Writer"]

    # A step pointing to an agent that is not in the export: the room is made, the flow is left out.
    data["room"]["config"]["workflow"]["nodes"][1]["data"]["agent"] = 9
    res = client.post("/api/rooms/import", json={"data": data}).json()
    assert "workflow" not in res["room"]["config"] and any("workflow" in w for w in res["warnings"])
