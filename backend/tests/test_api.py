from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db import SessionLocal
from app.main import app
from app.models import Credential
from app.security import decrypt_secret

from .conftest import PASSWORD, finished, make_room, run_message


def test_auth_required_and_login(client):
    with TestClient(app) as anon:
        assert anon.get("/api/agents").status_code == 401
        assert anon.post("/api/auth/login", json={"password": "nope"}).status_code == 401
        assert anon.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200
        assert anon.get("/api/agents").status_code == 200


def test_setup_only_once(client):
    assert client.post("/api/auth/setup", json={"password": "another1"}).status_code == 409


def test_credential_secret_is_encrypted_and_hidden(client):
    r = client.post(
        "/api/credentials", json={"label": "Main", "provider": "anthropic", "secret": "sk-ant-api03-SECRET1234"}
    )
    assert r.status_code == 201
    body = r.json()
    assert "secret" not in body and "secret_enc" not in body
    assert body["hint"] == "sk-…1234"
    with SessionLocal() as db:
        cred = db.scalars(select(Credential).where(Credential.id == body["id"])).one()
        assert "SECRET" not in cred.secret_enc
        assert decrypt_secret(cred.secret_enc) == "sk-ant-api03-SECRET1234"
    assert all("secret" not in c for c in client.get("/api/credentials").json())


def test_missing_key_fails_run_with_clear_error(client):
    room = make_room(
        client, strategy="single", lead={"name": "Gemini agent", "provider": "gemini", "model": "gemini-2.5-flash"}
    )
    _, _, events = run_message(client, room["id"])
    result = finished(events)
    assert result["status"] == "failed"
    assert "No API key" in result["error"]


def test_manager_delegates_and_approval_flow(client):
    room = make_room(
        client,
        strategy="manager",
        lead={"name": "Lead"},
        members=[
            {"name": "Writer", "tools": [{"name": "write_file"}]},
            {"name": "Helper", "tools": [{"name": "list_files"}]},
        ],
    )

    def approve(event, run_id):
        if event["type"] == "approval_required":
            r = client.post(f"/api/runs/{run_id}/approvals/{event['data']['approval_id']}", json={"approved": True})
            assert r.status_code == 200

    conv, run_id, events = run_message(client, room["id"], on_event=approve)
    result = finished(events)
    assert result["status"] == "completed", result
    started = {e["agent_name"] for e in events if e["type"] == "agent_started"}
    assert started == {"Lead", "Writer", "Helper"}
    delegated = [e for e in events if e["type"] == "agent_started" and e["agent_name"] != "Lead"]
    lead_span = next(e for e in events if e["type"] == "agent_started" and e["agent_name"] == "Lead")["data"]["span"]
    assert all(e["data"]["parent_span"] == lead_span for e in delegated)
    assert any(e["type"] == "approval_resolved" and e["data"]["approved"] for e in events)
    files = client.get(f"/api/rooms/{room['id']}/files").json()
    assert [f["path"] for f in files] == ["demo-notes.md"]

    data = client.get(f"/api/conversations/{conv['id']}").json()
    assert [m["role"] for m in data["messages"]] == ["user", "assistant"]
    # Persisted events can be replayed after the run ended (no text deltas).
    replay = client.get(f"/api/runs/{run_id}").json()["events"]
    assert replay and all(e["type"] != "text_delta" for e in replay)


def test_declined_approval_is_reported_to_agent(client):
    room = make_room(client, strategy="single", lead={"name": "Coder", "tools": [{"name": "run_python"}]})

    def decline(event, run_id):
        if event["type"] == "approval_required":
            client.post(f"/api/runs/{run_id}/approvals/{event['data']['approval_id']}", json={"approved": False})

    _, _, events = run_message(client, room["id"], on_event=decline)
    assert finished(events)["status"] == "completed"
    result = next(e for e in events if e["type"] == "tool_result")
    assert result["data"]["is_error"] and "declined" in result["data"]["content"]


def test_approvals_can_be_switched_off_per_room(client):
    room = make_room(
        client, strategy="single", approvals_enabled=False, lead={"name": "Coder2", "tools": [{"name": "run_python"}]}
    )
    _, _, events = run_message(client, room["id"])
    assert not any(e["type"] == "approval_required" for e in events)
    result = next(e for e in events if e["type"] == "tool_result")
    assert "45" in result["data"]["content"]  # print(sum(range(10)))


def test_token_limit_stops_run(client):
    # The limit is checked between model calls, so the agent needs a tool round-trip.
    room = make_room(
        client,
        strategy="single",
        limits={"max_tokens": 10},
        lead={"name": "Limited", "tools": [{"name": "list_files"}]},
    )
    _, _, events = run_message(client, room["id"])
    result = finished(events)
    assert result["status"] == "limit_reached"
    assert "token limit" in result["error"]


def test_pipeline_and_discussion(client):
    pipe = make_room(client, strategy="pipeline", members=[{"name": "First"}, {"name": "Second"}])
    _, _, events = run_message(client, pipe["id"])
    assert finished(events)["author_id"] == pipe["members"][1]["id"]
    # The manager is not part of the pipeline.
    assert [e["agent_name"] for e in events if e["type"] == "agent_started"] == ["First", "Second"]

    talk = make_room(
        client,
        strategy="discussion",
        config={"rounds": 2},
        lead={"name": "Chair"},
        members=[{"name": "Alice"}, {"name": "Bob"}],
    )
    _, _, events = run_message(client, talk["id"])
    names = [e["agent_name"] for e in events if e["type"] == "agent_started"]
    # Two rounds of the members, then the manager concludes.
    assert names == ["Alice", "Bob", "Alice", "Bob", "Chair"]
    assert finished(events)["author_id"] == talk["lead"]["id"]


def test_settings_and_usage(client):
    r = client.put("/api/settings", json={"language": "en", "limits": {"max_cost_usd_per_run": 0.5}})
    assert r.status_code == 200
    assert r.json()["language"] == "en"
    assert r.json()["limits"]["max_cost_usd_per_run"] == 0.5
    assert client.put("/api/settings", json={"limits": {"monthly_cost_usd": -1}}).status_code == 400
    usage = client.get("/api/usage").json()
    assert usage["month"]["tokens"] > 0
