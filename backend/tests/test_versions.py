from .conftest import make_room, make_user, rule, run_message


def test_versions_history_and_restore(client):
    room = make_room(client, name="Versions", strategy="single", lead={"name": "Bot", "system_prompt": "v1 prompt"})
    agent = room["lead"]
    aid = agent["id"]
    v_start = agent["version"]
    client.put(f"/api/agents/{aid}", json={**agent, "system_prompt": "v2 prompt"})
    # Saving without changes does not create a version; moving in the team neither.
    same = client.put(f"/api/agents/{aid}", json={**agent, "system_prompt": "v2 prompt"}).json()
    assert same["version"] == v_start + 1
    client.put(f"/api/agents/{aid}", json={**agent, "system_prompt": "v2 prompt", "model": "demo-x"})

    versions = client.get(f"/api/agents/{aid}/versions").json()
    assert [v["version"] for v in versions][:3] == [v_start + 2, v_start + 1, v_start]
    assert versions[0]["changed"] == ["model"] and versions[1]["changed"] == ["system_prompt"]
    assert versions[0]["user"] == "admin"
    detail = client.get(f"/api/agents/{aid}/versions/{v_start + 1}").json()
    assert detail["snapshot"]["system_prompt"] == "v2 prompt" and detail["previous"]["system_prompt"] == "v1 prompt"

    restored = client.post(f"/api/agents/{aid}/versions/{v_start}/restore").json()
    assert restored["system_prompt"] == "v1 prompt" and restored["version"] == v_start + 3
    assert client.get(f"/api/agents/{aid}/versions").json()[0]["note"] == f"restored version {v_start}"

    # Runs remember the version they used.
    _, run_id, _ = run_message(client, room["id"], "Ahoj")
    assert client.get(f"/api/runs/{run_id}").json()["run"]["agent_versions"] == {aid: v_start + 3}


def test_version_permissions(client):
    room = make_room(client, name="VersionsGuard", strategy="single", lead={"name": "Bot"})
    aid = room["lead"]["id"]
    _, viewer = make_user(client, [rule("rooms", "view", [room["id"]])])
    assert viewer.get(f"/api/agents/{aid}/versions").status_code == 200
    assert viewer.post(f"/api/agents/{aid}/versions/1/restore").status_code == 403
    _, stranger = make_user(client, [])
    assert stranger.get(f"/api/agents/{aid}/versions").status_code == 404
