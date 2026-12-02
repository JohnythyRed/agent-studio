from fastapi.testclient import TestClient

from .conftest import finished, make_room, make_user, rule, run_message


def test_api_tokens(client):
    created = client.post("/api/me/tokens", json={"name": "tester"}).json()
    token = created["token"]
    assert token.startswith("as_") and created["hint"].endswith(token[-4:])
    assert all("token" not in t for t in client.get("/api/me/tokens").json())  # never shown again
    bare = TestClient(client.app)
    assert bare.get("/api/rooms").status_code == 401
    auth = {"Authorization": f"Bearer {token}"}
    assert bare.get("/api/rooms", headers=auth).status_code == 200
    assert bare.get("/api/auth/me", headers=auth).json()["username"] == "admin"
    assert bare.get("/api/rooms", headers={"Authorization": "Bearer as_wrong"}).status_code == 401
    assert bare.get("/api/rooms", headers={"Authorization": "Bearer something"}).status_code == 401
    past = client.post("/api/me/tokens", json={"name": "old", "expires_at": "2020-01-01T00:00:00Z"})
    assert past.status_code == 400
    client.delete(f"/api/me/tokens/{created['id']}")
    assert bare.get("/api/rooms", headers=auth).status_code == 401


def test_operator_on_one_room(client):
    room_a = make_room(client, name="A", strategy="single", lead={"name": "Bot"})
    room_b = make_room(client, name="B", strategy="single", lead={"name": "Bot"})
    admin_conv, _, _ = run_message(client, room_a["id"], "Tajné zadání admina")
    _, op = make_user(client, [rule("rooms", "use", [room_a["id"]])])

    assert [r["id"] for r in op.get("/api/rooms").json()] == [room_a["id"]]
    assert op.get(f"/api/rooms/{room_a['id']}").json()["my_level"] == "use"
    assert op.get(f"/api/rooms/{room_b['id']}").status_code == 404
    assert op.get(f"/api/rooms/{room_b['id']}/agents").status_code == 404
    # Can run the room, in own conversations only.
    conv, run_id, events = run_message(op, room_a["id"], "Moje zadání")
    assert finished(events)["status"] == "completed"
    assert [c["id"] for c in op.get(f"/api/rooms/{room_a['id']}/conversations").json()] == [conv["id"]]
    assert op.get(f"/api/conversations/{admin_conv['id']}").status_code == 404
    # ...while the admin (room editor) sees both.
    ids = {c["id"] for c in client.get(f"/api/rooms/{room_a['id']}/conversations").json()}
    assert {conv["id"], admin_conv["id"]} <= ids
    assert client.get(f"/api/runs/{run_id}").json()["run"]["user_id"]
    # Cannot change anything.
    assert op.put(f"/api/rooms/{room_a['id']}", json={**room_a, "name": "X"}).status_code == 403
    assert op.post(f"/api/rooms/{room_a['id']}/agents", json={"name": "Spy"}).status_code == 403
    assert op.put(f"/api/agents/{room_a['lead_agent_id']}", json=room_a["lead"]).status_code == 403
    assert op.post("/api/rooms", json={"name": "Mine"}).status_code == 403
    assert op.post("/api/kb", json={"name": "x", "kind": "documents"}).status_code == 403
    assert op.put("/api/settings", json={"approvals_enabled": False}).status_code == 403
    assert op.get("/api/credentials").json() == []
    assert op.get("/api/users").json()[0]["username"].startswith("user")  # only themselves
    assert len(op.get("/api/users").json()) == 1
    assert op.get("/api/usage").json()["scope"] == "mine"
    # A token of the operator has the same limits.
    token = op.post("/api/me/tokens", json={"name": "t"}).json()["token"]
    bare = TestClient(client.app)
    bare.portal = client.portal
    headers = {"Authorization": f"Bearer {token}"}
    assert bare.put(f"/api/rooms/{room_a['id']}", json={**room_a, "name": "X"}, headers=headers).status_code == 403
    assert bare.get(f"/api/rooms/{room_b['id']}", headers=headers).status_code == 404


def test_viewer_and_selected_editor(client):
    room_a = make_room(client, name="A", strategy="single", lead={"name": "Bot"})
    room_b = make_room(client, name="B", strategy="single", lead={"name": "Bot"})
    _, viewer = make_user(client, [rule("rooms", "view")])
    assert viewer.get(f"/api/rooms/{room_b['id']}/agents").status_code == 200
    assert viewer.post(f"/api/rooms/{room_a['id']}/conversations", json={}).status_code == 403
    assert viewer.get(f"/api/rooms/{room_a['id']}/files").status_code == 403

    _, editor = make_user(client, [rule("rooms", "edit", [room_a["id"]]), rule("rooms", "view", [room_b["id"]])])
    r = editor.put(f"/api/rooms/{room_a['id']}", json={**room_a, "name": "A2"})
    assert r.status_code == 200 and r.json()["name"] == "A2"
    assert editor.put(f"/api/rooms/{room_b['id']}", json={**room_b, "name": "B2"}).status_code == 403
    # Cannot hang its room under a room it does not edit, nor create new rooms.
    assert editor.put(f"/api/rooms/{room_a['id']}", json={**room_a, "parent_room_id": room_b["id"]}).status_code == 400
    assert editor.post("/api/rooms", json={"name": "New"}).status_code == 403
    # Copying an agent into a room it only views is refused.
    assert editor.post(f"/api/agents/{room_a['lead_agent_id']}/copy", json={"room_id": room_b["id"]}).status_code == 403


def test_no_privilege_escalation(client):
    _, manager = make_user(client, [rule("users", "edit"), rule("roles", "edit"), rule("rooms", "use")])
    # Cannot create a role stronger than itself, nor grant the admin role.
    assert manager.post("/api/roles", json={"name": "god", "rules": [rule("rooms", "edit")]}).status_code == 403
    assert (
        manager.post("/api/users", json={"username": "evil", "role_id": "admin", "password": "123456"}).status_code
        == 403
    )
    weaker = manager.post("/api/roles", json={"name": "weaker", "rules": [rule("rooms", "view")]})
    assert weaker.status_code == 201
    created = manager.post(
        "/api/users", json={"username": "minion", "role_id": weaker.json()["id"], "password": "123456"}
    )
    assert created.status_code == 201
    # Cannot touch the administrator or edit the built-in admin role.
    admin = next(u for u in manager.get("/api/users").json() if u["username"] == "admin")
    assert manager.put(f"/api/users/{admin['id']}", json={**admin, "role_id": weaker.json()["id"]}).status_code == 403
    assert manager.delete(f"/api/users/{admin['id']}").status_code == 403
    assert manager.put("/api/roles/admin", json={"name": "x", "rules": []}).status_code in (400, 403)
    me = manager.get("/api/auth/me").json()
    assert (
        manager.put(f"/api/users/{me['id']}", json={**me, "username": me["username"], "role_id": "admin"}).status_code
        == 403
    )


def test_last_admin_and_deactivation(client):
    admin = client.get("/api/auth/me").json()
    body = {"username": "admin", "role_id": "editor", "active": True}
    assert client.put(f"/api/users/{admin['id']}", json=body).status_code in (400, 403)
    user, other = make_user(client, [rule("rooms", "view")])
    assert other.get("/api/rooms").status_code == 200
    client.put(f"/api/users/{user['id']}", json={**user, "role_id": user["role"]["id"], "active": False})
    # Deactivation ends access to the building (the account itself stays logged in for its other buildings).
    r = other.get("/api/rooms")
    assert r.status_code == 403 and r.json()["detail"] == "no_building_access"


def test_per_user_monthly_limit(client):
    room = make_room(client, name="Limited", strategy="single", lead={"name": "Bot"})
    _, op = make_user(client, [rule("rooms", "use", [room["id"]])], limits={"monthly_tokens": 0})
    _, _, events = run_message(op, room["id"], "Ahoj")
    assert finished(events)["status"] == "limit_reached"


def test_schedule_runs_as_owner(client):
    room = make_room(client, name="Plans", strategy="single", lead={"name": "Bot"})
    user, op = make_user(client, [rule("rooms", "use", [room["id"]])])
    s = op.post(f"/api/rooms/{room['id']}/schedules", json={"name": "Moje", "trigger": {"type": "manual"}}).json()
    hook = op.post(f"/api/schedules/{s['id']}/webhook").json()
    # Others with only 'use' do not see it; the room's editor (admin) does.
    _, other = make_user(client, [rule("rooms", "use", [room["id"]])])
    assert other.get(f"/api/rooms/{room['id']}/schedules").json() == []
    assert [x["id"] for x in client.get(f"/api/rooms/{room['id']}/schedules").json()] == [s["id"]]
    # Once the owner loses access, the webhook no longer starts anything.
    weaker = client.post("/api/roles", json={"name": "no-rooms", "rules": []}).json()
    client.put(f"/api/users/{user['id']}", json={**user, "role_id": weaker["id"]})
    assert TestClient(client.app).post(hook["path"], json={}).status_code == 403


def test_api_keys_for_other_users(client):
    room = make_room(client, name="Klíče", strategy="single", lead={"name": "Bot"})
    target, target_client = make_user(client, [rule("rooms", "use", [room["id"]])])
    stronger, _ = make_user(client, [rule("rooms", "edit")])
    # The admin may always; the key acts as the user and is shown once.
    r = client.post(f"/api/users/{target['id']}/tokens", json={"name": "pro integraci"})
    assert r.status_code == 201, r.text
    token = r.json()["token"]
    assert r.json()["created_by"] and "token" not in client.get(f"/api/users/{target['id']}/tokens").json()[0]
    me = TestClient(client.app).get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).json()
    assert me["id"] == target["id"]

    # Without the right: refused; with it, only for users whose permissions you have yourself.
    _, plain = make_user(client, [rule("rooms", "edit"), rule("users", "view")])
    assert plain.post(f"/api/users/{target['id']}/tokens", json={"name": "x"}).status_code == 403
    _, issuer = make_user(client, [rule("rooms", "use", [room["id"]]), rule("user_tokens", "edit")])
    assert issuer.post(f"/api/users/{target['id']}/tokens", json={"name": "ok"}).status_code == 201
    assert issuer.post(f"/api/users/{stronger['id']}/tokens", json={"name": "x"}).status_code == 403
    admin_id = client.get("/api/auth/me").json()["id"]
    assert issuer.post(f"/api/users/{admin_id}/tokens", json={"name": "x"}).status_code == 403
    # They see the users they may issue keys for, and can list and revoke those keys.
    listed = {u["id"] for u in issuer.get("/api/users").json()}
    assert target["id"] in listed
    keys = issuer.get(f"/api/users/{target['id']}/tokens").json()
    assert len(keys) == 2
    assert issuer.delete(f"/api/users/{target['id']}/tokens/{keys[0]['id']}").status_code == 204
    # Selected users only.
    _, narrow = make_user(client, [rule("rooms", "edit"), rule("user_tokens", "edit", [stronger["id"]])])
    assert narrow.post(f"/api/users/{target['id']}/tokens", json={"name": "x"}).status_code == 404
    assert narrow.post(f"/api/users/{stronger['id']}/tokens", json={"name": "x"}).status_code == 201
    assert target_client.get("/api/me/tokens").status_code == 200


def test_expire_token_early_keeps_it_listed(client):
    target, _ = make_user(client, [rule("rooms", "view")])
    made = client.post(f"/api/users/{target['id']}/tokens", json={"name": "dočasný"}).json()
    headers = {"Authorization": f"Bearer {made['token']}"}
    assert TestClient(client.app).get("/api/auth/me", headers=headers).status_code == 200
    r = client.post(f"/api/users/{target['id']}/tokens/{made['id']}/expire")
    assert r.status_code == 200 and r.json()["status"] == "revoked" and r.json()["revoked_by_name"]
    assert TestClient(client.app).get("/api/auth/me", headers=headers).status_code == 401
    listed = client.get(f"/api/users/{target['id']}/tokens").json()
    assert [t["status"] for t in listed] == ["revoked"]
    own = client.post("/api/me/tokens", json={"name": "můj"}).json()
    assert client.post(f"/api/me/tokens/{own['id']}/expire").json()["status"] == "revoked"
    assert any(t["id"] == own["id"] and t["status"] == "revoked" for t in client.get("/api/me/tokens").json())
