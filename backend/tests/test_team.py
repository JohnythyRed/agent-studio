from .conftest import make_agent, make_room


def test_new_room_starts_with_a_manager(client):
    room = make_room(client)
    assert len(room["agents"]) == 1
    manager = room["agents"][0]
    assert manager["is_lead"] and manager["id"] == room["lead_agent_id"]
    assert room["strategy"] == "manager"
    detail = client.get(f"/api/agents/{manager['id']}").json()
    assert detail["is_lead"] and detail["room_id"] == room["id"] and detail["system_prompt"]
    # The manager can be edited but not deleted.
    assert client.delete(f"/api/agents/{manager['id']}").status_code == 400


def test_manager_uses_a_provider_you_have_a_key_for(client):
    client.post("/api/credentials", json={"label": "k", "provider": "anthropic", "secret": "sk-ant-test-123456"})
    assert client.get("/api/meta").json()["default_model"] == {"provider": "anthropic", "model": "claude-opus-5-5"}
    manager = make_room(client)["lead"]
    assert (manager["provider"], manager["model"]) == ("anthropic", "claude-opus-5-5")


def test_team_order_keeps_manager_first(client):
    room = make_room(client, members=[{"name": "A"}, {"name": "B"}, {"name": "C"}])
    a, b, c = (m["id"] for m in room["members"])
    lead = room["lead_agent_id"]
    r = client.put(f"/api/rooms/{room['id']}/agents/order", json={"agent_ids": [c, lead, a, b]})
    assert [x["id"] for x in r.json()] == [lead, c, a, b]
    assert client.put(f"/api/rooms/{room['id']}/agents/order", json={"agent_ids": [a, b]}).status_code == 400
    assert [x["name"] for x in client.get(f"/api/rooms/{room['id']}").json()["agents"]][1:] == ["C", "A", "B"]


def test_copy_agents_between_rooms(client):
    source = make_room(client, name="Source", members=[{"name": "Researcher", "tools": [{"name": "web_search"}]}])
    target = make_room(client, name="Target")
    researcher = source["members"][0]

    copy = client.post(f"/api/agents/{researcher['id']}/copy", json={"room_id": target["id"]}).json()
    assert copy["room_id"] == target["id"] and copy["id"] != researcher["id"]
    assert copy["tools"] == researcher["tools"] and not copy["is_lead"]

    # The copy is independent of the original.
    client.put(f"/api/agents/{researcher['id']}", json={**researcher, "name": "Renamed"})
    assert client.get(f"/api/agents/{copy['id']}").json()["name"] == "Researcher"

    # Copying a manager adds a regular member; the target keeps its own manager.
    manager_copy = client.post(f"/api/agents/{source['lead_agent_id']}/copy", json={"room_id": target["id"]}).json()
    assert not manager_copy["is_lead"]
    team = client.get(f"/api/rooms/{target['id']}/agents").json()
    assert [a["is_lead"] for a in team] == [True, False, False]

    dup = client.post(f"/api/agents/{copy['id']}/duplicate").json()
    assert dup["name"] == "Researcher (copy)" and dup["room_id"] == target["id"]


def test_deleting_a_room_deletes_its_agents(client):
    room = make_room(client, members=[{"name": "Temp"}])
    member = room["members"][0]
    assert client.delete(f"/api/rooms/{room['id']}").status_code == 204
    assert client.get(f"/api/agents/{member['id']}").status_code == 404
    assert client.get(f"/api/agents/{room['lead_agent_id']}").status_code == 404


def test_members_can_be_added_and_removed(client):
    room = make_room(client)
    agent = make_agent(client, room["id"], "Helper")
    assert [a["name"] for a in client.get(f"/api/rooms/{room['id']}/agents").json()][1:] == ["Helper"]
    assert client.delete(f"/api/agents/{agent['id']}").status_code == 204
    assert len(client.get(f"/api/rooms/{room['id']}/agents").json()) == 1


def test_room_keys_belong_to_the_room(client):
    room = make_room(client, name="Keys room", members=[{"name": "Writer"}])
    other = make_room(client, name="Other keys room")
    key = client.post(
        "/api/credentials",
        json={"room_id": room["id"], "label": "room key", "provider": "openai", "secret": "sk-room-1234"},
    ).json()
    assert key["room_id"] == room["id"]
    assert [k["id"] for k in client.get(f"/api/credentials?room_id={room['id']}").json()] == [key["id"]]
    assert key["id"] not in [k["id"] for k in client.get("/api/credentials?scope=global").json()]
    # A room's own key makes it the default model for new agents there (unless a better global one exists).
    assert client.get(f"/api/rooms/{room['id']}").json()["default_model"]["provider"] in ("openai", "anthropic")

    writer = room["members"][0]
    body = {**writer, "provider": "openai", "model": "gpt-5", "credential_id": key["id"]}
    assert client.put(f"/api/agents/{writer['id']}", json=body).status_code == 200
    # Agents of another room cannot pick this key.
    lead = other["lead"]
    assert client.put(f"/api/agents/{lead['id']}", json={**lead, "credential_id": key["id"]}).status_code == 400
    # A copy in another room falls back to that room's keys.
    copy = client.post(f"/api/agents/{writer['id']}/copy", json={"room_id": other["id"]}).json()
    assert copy["credential_id"] is None
    # Knowledge bases only take global keys.
    kb = {"name": "kb", "kind": "vector", "embedding": {"provider": "openai", "model": "m", "credential_id": key["id"]}}
    assert client.post("/api/kb", json=kb).status_code == 400

    # Deleting the room deletes its keys.
    assert client.delete(f"/api/rooms/{room['id']}").status_code == 204
    assert key["id"] not in [k["id"] for k in client.get("/api/credentials").json()]


def test_default_key_is_per_scope(client):
    room = make_room(client, name="Defaults")
    make = lambda label, **kw: client.post(  # noqa: E731
        "/api/credentials", json={"label": label, "provider": "gemini", "secret": "AIza-123456789", **kw}
    ).json()
    global_default = make("Defaults global", is_default=True)
    room_default = make("Defaults room", room_id=room["id"], is_default=True)
    keys = {k["id"]: k for k in client.get("/api/credentials").json()}
    # Making a room key the default does not take the flag away from the global default.
    assert keys[global_default["id"]]["is_default"] and keys[room_default["id"]]["is_default"]


def test_manager_alone_answers_itself(client):
    from .conftest import finished, run_message

    room = make_room(client, lead={"name": "Solo manager", "provider": "mock", "model": "demo"})
    _, _, events = run_message(client, room["id"], "Ahoj")
    assert finished(events)["status"] == "completed"
    assert [e["agent_name"] for e in events if e["type"] == "agent_started"] == ["Solo manager"]


def test_agent_tool_wording(client):
    from app.db import SessionLocal
    from app.engine.runner import build_runtime
    from app.models import Agent
    from app.plugins import TOOLS

    room = make_room(client, name="Nástroje", strategy="single", lead={"name": "Manažer"})
    original = TOOLS["write_file"].description
    tools = [
        {
            "name": "write_file",
            "require_approval": True,
            "description": "Ukládej jen do složky vystupy/.",
            "param_descriptions": {"path": "Cesta začínající vystupy/", "nope": "ignored", "content": " "},
        }
    ]
    agent = room["lead"]
    r = client.put(f"/api/agents/{agent['id']}", json={**agent, "tools": tools})
    assert r.status_code == 200, r.text
    saved = r.json()["tools"][0]
    assert saved["param_descriptions"] == {"path": "Cesta začínající vystupy/", "nope": "ignored"}
    with SessionLocal() as db:
        runtime = build_runtime(db, db.get(Agent, agent["id"]), None)
    tool, approval = runtime.tools[0]
    assert approval is True and tool.description == "Ukládej jen do složky vystupy/."
    assert tool.parameters["properties"]["path"]["description"] == "Cesta začínající vystupy/"
    assert "nope" not in tool.parameters["properties"]
    # The registered tool is untouched.
    assert TOOLS["write_file"].description == original
    assert TOOLS["write_file"].parameters["properties"]["path"].get("description") != "Cesta začínající vystupy/"
