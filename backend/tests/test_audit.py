import time

from .conftest import make_room, make_user, rule, run_message


def entries(client, **params):
    # The middleware writes after the response: give it a moment.
    for _ in range(40):
        items = client.get("/api/audit", params=params).json()["items"]
        if items:
            return items
        time.sleep(0.05)
    return []


def test_actions_are_logged(client):
    room = make_room(client, name="Auditovaný", strategy="single", lead={"name": "Bot"})
    items = entries(client, room_id=room["id"], action="PUT /api/agents")
    assert items and items[0]["label"]["cs"] == "Úprava agenta" and items[0]["source"] == "ui"
    assert items[0]["username"] == "admin" and items[0]["target_type"] == "agent" and items[0]["target_name"] == "Bot"
    created = entries(client, action="POST /api/rooms", q="Auditovaný")
    assert created and created[0]["status"] == 201

    # Via an API key the source and the key's name are recorded.
    token = client.post("/api/me/tokens", json={"name": "CRM integrace"}).json()["token"]
    api = client.__class__(client.app, headers={"Authorization": f"Bearer {token}"})
    api.portal = client.portal
    api.put(f"/api/rooms/{room['id']}", json={**room, "description": "z API"})
    via_api = entries(client, room_id=room["id"], source="api")
    assert via_api and via_api[0]["source_detail"] == "CRM integrace"

    # Approvals and risky agent tools.
    tools = [{"name": "write_file", "require_approval": True}]
    client.put(
        f"/api/agents/{room['lead_agent_id']}",
        json={"name": "Bot", "provider": "mock", "model": "demo", "tools": tools},
    )

    def approve(event, run_id):
        if event["type"] == "approval_required":
            client.post(f"/api/runs/{run_id}/approvals/{event['data']['approval_id']}", json={"approved": True})

    run_message(client, room["id"], "Zapiš poznámku", on_event=approve)
    agent = entries(client, source="agent", room_id=room["id"])
    assert agent and agent[0]["action"] == "agent:tool:write_file" and agent[0]["source_detail"] == "Bot"
    assert entries(client, action="approvals", room_id=room["id"])


def test_secrets_and_failed_logins_never_stored(client):
    anon = client.__class__(client.app)
    anon.post("/api/auth/login", json={"username": "admin", "password": "tajne-spatne-heslo"})
    failed = entries(client, action="login:failed")
    assert failed and failed[0]["username"] == "admin"
    everything = client.get("/api/audit", params={"limit": 500}).text
    assert "tajne-spatne-heslo" not in everything
    client.post("/api/credentials", json={"label": "K", "provider": "openai", "secret": "sk-super-secret-123456"})
    assert "sk-super-secret" not in client.get("/api/audit", params={"limit": 500}).text


def test_visibility(client):
    user, other = make_user(client, [rule("rooms", "edit")])
    other.post("/api/rooms", json={"name": "Cizí room", "strategy": "single"})
    mine = entries(other)
    assert mine and all(e["user_id"] == user["id"] for e in mine)
    assert other.get("/api/audit").json()["all_users"] is False
    assert any(e["user_id"] == user["id"] for e in entries(client, user_id=user["id"]))
    _, auditor = make_user(client, [rule("audit", "view")])
    assert auditor.get("/api/audit").json()["all_users"] is True
    csv = client.get("/api/audit/export.csv")
    assert csv.status_code == 200 and "Room created" in csv.content.decode("utf-8-sig")
