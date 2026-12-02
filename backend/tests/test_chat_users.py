"""End users of the simple chat (/chat): the built-in role "user" and chat-only roles."""

from fastapi.testclient import TestClient

from app.access import chat_allowed

from .conftest import _counter, finished, make_room, make_user, rule, run_message


def chat_user(client, role_id="user"):
    """A member with the given (chat-only) role; returns (user, logged-in TestClient)."""
    _counter["n"] += 1
    username = f"chat{_counter['n']}"
    r = client.post("/api/users", json={"username": username, "role_id": role_id, "password": "temp-pass1"})
    assert r.status_code == 201, r.text
    other = TestClient(client.app)
    other.portal = client.portal
    assert other.post("/api/auth/login", json={"username": username, "password": "temp-pass1"}).status_code == 200
    assert other.post("/api/auth/password", json={"current": "temp-pass1", "new": "own-pass-1"}).status_code == 200
    return r.json(), other


def test_builtin_user_role(client):
    roles = {r["id"]: r for r in client.get("/api/roles").json()}
    role = roles["user"]
    assert role["builtin"] and role["chat_only"] and not role["is_admin"]
    assert role["name"] == "Uživatel"
    assert role["rules"] == [rule("rooms", "use")]
    # Cannot be deleted; its rooms can be changed, it stays chat-only.
    assert client.delete("/api/roles/user").status_code == 400
    room = make_room(client, name="Jen tahle", strategy="single", lead={"name": "Bot"})
    body = {"name": role["name"], "description": role["description"], "chat_only": False}
    r = client.put("/api/roles/user", json={**body, "rules": [rule("rooms", "use", [room["id"]])]})
    assert r.status_code == 200, r.text
    assert r.json()["chat_only"] and r.json()["rules"] == [rule("rooms", "use", [room["id"]])]
    try:
        _, user = chat_user(client)
        assert [x["id"] for x in user.get("/api/rooms").json()] == [room["id"]]
    finally:
        client.put("/api/roles/user", json={**body, "rules": [rule("rooms", "use")]})
    # The administrator role still cannot be changed.
    assert client.put("/api/roles/admin", json={"name": "X", "rules": []}).status_code == 400


def test_chat_user_uses_rooms_and_nothing_else(client):
    room = make_room(
        client,
        name="Obchodní tým",
        strategy="manager",
        lead={"name": "Lead"},
        members=[{"name": "Writer", "tools": [{"name": "write_file"}]}, {"name": "Helper"}],
    )

    def admin_approves(event, run_id):
        if event["type"] == "approval_required":
            client.post(f"/api/runs/{run_id}/approvals/{event['data']['approval_id']}", json={"approved": True})

    admin_conv, _, _ = run_message(client, room["id"], "Zadání admina", on_event=admin_approves)
    me, user = chat_user(client)

    info = user.get("/api/auth/me").json()
    assert info["chat_only"] and info["role"]["chat_only"] and not info["is_admin"]
    assert client.get("/api/auth/me").json()["chat_only"] is False
    listed = {r["id"]: r for r in user.get("/api/rooms").json()}
    assert listed[room["id"]]["my_level"] == "use"
    assert listed[room["id"]]["config"] == {}  # how the room is built stays hidden
    assert {a["name"] for a in listed[room["id"]]["agents"]} == {"Lead", "Writer", "Helper"}

    # Chat in a manager room, approving its own run's tool call inline.
    def approve(event, run_id):
        if event["type"] == "approval_required":
            r = user.post(f"/api/runs/{run_id}/approvals/{event['data']['approval_id']}", json={"approved": True})
            assert r.status_code == 200

    conv, run_id, events = run_message(user, room["id"], "Moje zadání", on_event=approve)
    assert finished(events)["status"] == "completed"
    # Developer view: every step is there (agents, delegations, tool calls, usage).
    run = user.get(f"/api/runs/{run_id}").json()
    types = {e["type"] for e in run["events"]}
    assert {"agent_started", "tool_call", "tool_result"} <= types
    assert {e["agent_name"] for e in run["events"] if e["type"] == "agent_started"} == {"Lead", "Writer", "Helper"}
    assert user.get(f"/api/runs/{run_id}/usage").status_code == 200
    assert [c["id"] for c in user.get(f"/api/rooms/{room['id']}/conversations").json()] == [conv["id"]]
    assert user.get(f"/api/conversations/{conv['id']}").json()["messages"][-1]["role"] == "assistant"
    assert user.patch(f"/api/conversations/{conv['id']}", json={"title": "Moje"}).status_code == 200
    assert user.get("/api/pending").status_code == 200
    assert user.get("/api/notifications").status_code == 200
    # Only own conversations.
    assert user.get(f"/api/conversations/{admin_conv['id']}").status_code == 404
    # Own UI prefs incl. the developer switch.
    assert user.put("/api/me/ui", json={"chat_developer": True}).json()["chat_developer"] is True
    assert user.get("/api/me/ui").json()["chat_developer"] is True

    # Designer areas are refused, also reading them.
    rid = room["id"]
    for method, path in [
        ("get", f"/api/rooms/{rid}/agents"),
        ("get", f"/api/agents/{room['lead_agent_id']}"),
        ("get", f"/api/rooms/{rid}/variables"),
        ("get", f"/api/rooms/{rid}/files"),
        ("get", "/api/kb"),
        ("get", "/api/settings"),
        ("get", "/api/tasks"),
        ("get", "/api/users"),
        ("get", "/api/roles"),
        ("get", "/api/credentials"),
        ("get", "/api/usage"),
        ("get", "/api/audit"),
        ("get", "/api/stats"),
        ("post", "/api/rooms"),
        ("post", "/api/me/tokens"),
        ("post", "/api/approvals/bulk"),
    ]:
        r = getattr(user, method)(path, **({"json": {}} if method == "post" else {}))
        assert r.status_code == 403, (method, path, r.status_code)
        assert r.json()["detail"] == "chat_only"
    assert user.put(f"/api/rooms/{rid}", json={**room, "name": "X"}).status_code == 403
    assert user.delete(f"/api/rooms/{rid}").status_code == 403
    assert user.get(f"/api/rooms/{rid}").status_code == 200
    assert me["role"]["id"] == "user"


def test_custom_chat_only_role_is_limited_to_using_rooms(client):
    room = make_room(client, name="Pokoj pro chat", strategy="single", lead={"name": "Bot"})
    r = client.post(
        "/api/roles",
        json={"name": "Chat editor", "chat_only": True, "rules": [rule("rooms", "edit"), rule("knowledge", "edit")]},
    )
    assert r.status_code == 201 and r.json()["chat_only"]
    _, user = chat_user(client, r.json()["id"])
    info = user.get("/api/auth/me").json()
    assert info["rules"] == [rule("rooms", "use")]  # edit becomes use, other areas are dropped
    assert user.get(f"/api/rooms/{room['id']}").json()["my_level"] == "use"
    # A normal role (not chat-only) keeps its rights.
    _, editor = make_user(client, [rule("rooms", "edit", [room["id"]])])
    assert editor.get("/api/auth/me").json()["chat_only"] is False
    assert editor.get(f"/api/rooms/{room['id']}/agents").status_code == 200


def test_chat_routes():
    assert chat_allowed("GET", "/api/runs/{run_id}")
    assert chat_allowed("GET", "/api/runs/{run_id}/stream")
    assert chat_allowed("POST", "/api/runs/{run_id}/approvals/{approval_id}")
    assert chat_allowed("GET", "/api/rooms/{room_id}/files/{path:path}")
    assert not chat_allowed("DELETE", "/api/runs/{run_id}")
    assert not chat_allowed("GET", "/api/rooms/{room_id}/files")
    assert not chat_allowed("GET", "/api/rooms/{room_id}/agents")
    assert not chat_allowed("PUT", "/api/rooms/{room_id}")
    assert not chat_allowed("GET", "/api/runs/{run_id}/stream/extra")
