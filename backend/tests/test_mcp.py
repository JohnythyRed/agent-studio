import os
import sys
from pathlib import Path

from sqlalchemy import select

from app.db import SessionLocal
from app.mcp.config import clean_schema, tool_name
from app.models import McpServer

from .conftest import finished, make_agent, make_room, run_message

SERVER = str(Path(__file__).parent / "fixtures" / "mcp_demo_server.py")


def make_server(client, name="demo", **kw):
    body = {"name": name, "transport": "stdio", "command": sys.executable, "args": [SERVER], **kw}
    r = client.post("/api/mcp", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def test_tool_names_are_valid_for_all_providers():
    assert tool_name("GitHub Enterprise!", "create_issue") == "mcp_github_enterprise_create_issue"
    long = tool_name("server", "x" * 100)
    assert len(long) == 64 and long.startswith("mcp_server_")
    assert tool_name("a", "weird.name/with spaces") == "mcp_a_weird_name_with_spaces"
    assert clean_schema({"$schema": "x"}) == {"type": "object", "properties": {}}


def test_presets(client):
    presets = client.get("/api/mcp/presets").json()
    assert {"filesystem", "github"} <= {p["id"] for p in presets}


def test_secrets_are_encrypted_and_masked(client, monkeypatch):
    monkeypatch.setitem(os.environ, "ANTHROPIC_API_KEY", "app-secret")
    server = make_server(client, "envtest", env={"DEMO_TOKEN": "tok-123"}, approval_default=False)
    assert server["env_keys"] == ["DEMO_TOKEN"] and "tok-123" not in str(server)
    with SessionLocal() as db:
        row = db.scalars(select(McpServer).where(McpServer.id == server["id"])).one()
        assert "tok-123" not in row.secrets_enc

    # Keeping the value (null) and adding a new key through the API.
    body = {
        "name": "envtest",
        "transport": "stdio",
        "command": sys.executable,
        "args": [SERVER],
        "env": {"DEMO_TOKEN": None, "OTHER": "x"},
        "approval_default": False,
    }
    assert client.put(f"/api/mcp/{server['id']}", json=body).json()["env_keys"] == ["DEMO_TOKEN", "OTHER"]

    assert client.post(f"/api/mcp/{server['id']}/refresh").status_code == 200
    call = lambda name: client.post(  # noqa: E731
        f"/api/mcp/{server['id']}/call", json={"tool": "secret_env", "arguments": {"name": name}}
    ).json()["content"]
    assert call("DEMO_TOKEN") == "tok-123"
    # The app's own API keys never reach the MCP process.
    assert call("ANTHROPIC_API_KEY") == "<unset>"


def test_refresh_lists_tools_and_agent_uses_them(client):
    server = make_server(client)
    assert server["tools"] == [] and not server["connected"]
    refreshed = client.post(f"/api/mcp/{server['id']}/refresh").json()
    assert [t["name"] for t in refreshed["tools"]] == ["add", "secret_env", "fail"]
    assert refreshed["tools"][0]["model_name"] == "mcp_demo_add"
    assert refreshed["connected"]
    # Also from the (sync) read endpoint, which runs outside the event loop.
    assert client.get(f"/api/mcp/{server['id']}").json()["connected"]

    room = make_room(
        client, strategy="single", lead={"name": "Calculator", "mcp": [{"server_id": server["id"], "tools": ["add"]}]}
    )
    agent = room["lead"]

    def approve(event, run_id):
        if event["type"] == "approval_required":
            client.post(f"/api/runs/{run_id}/approvals/{event['data']['approval_id']}", json={"approved": True})

    _, _, events = run_message(client, room["id"], "secti", on_event=approve)
    # MCP tools need approval by default.
    assert any(e["type"] == "approval_required" and e["data"]["tool"] == "mcp_demo_add" for e in events)
    result = next(e for e in events if e["type"] == "tool_result")
    assert result["data"]["tool"] == "mcp_demo_add" and result["data"]["content"] == "2"
    assert finished(events)["status"] == "completed"
    assert client.get(f"/api/mcp/{server['id']}").json()["agent_ids"] == [agent["id"]]


def test_tool_errors_overrides_and_disabled_servers(client):
    server = make_server(
        client,
        "failing",
        approval_default=False,
        tool_overrides={"add": {"enabled": False}, "secret_env": {"enabled": False}},
    )
    client.post(f"/api/mcp/{server['id']}/refresh")
    room = make_room(
        client, strategy="single", lead={"name": "Breaker", "mcp": [{"server_id": server["id"]}]}
    )  # all tools
    _, _, events = run_message(client, room["id"], "boom")
    assert not any(e["type"] == "approval_required" for e in events)
    result = next(e for e in events if e["type"] == "tool_result")
    assert result["data"]["tool"] == "mcp_failing_fail" and result["data"]["is_error"]

    # A disabled server contributes no tools.
    body = {"name": "failing", "transport": "stdio", "command": sys.executable, "args": [SERVER], "enabled": False}
    client.put(f"/api/mcp/{server['id']}", json=body)
    _, _, events = run_message(client, room["id"], "boom")
    assert not any(e["type"] == "tool_call" for e in events)


def test_connection_errors_are_reported(client):
    server = make_server(client, "broken", command="definitely-not-a-command-xyz", args=[])
    r = client.post(f"/api/mcp/{server['id']}/refresh")
    assert r.status_code == 400 and "command not found" in r.json()["detail"]
    assert "command not found" in client.get(f"/api/mcp/{server['id']}").json()["last_error"]


def test_validation_and_delete(client):
    make_server(client, "unique-name")
    assert (
        client.post("/api/mcp", json={"name": "Unique Name", "transport": "stdio", "command": "x"}).status_code == 400
    )
    assert client.post("/api/mcp", json={"name": "h", "transport": "http", "url": "ftp://x"}).status_code == 400
    room = make_room(client)
    bad = {"name": "a", "mcp": [{"server_id": "missing"}]}
    assert client.post(f"/api/rooms/{room['id']}/agents", json=bad).status_code == 400

    server = make_server(client, "to-delete")
    agent = make_agent(client, room["id"], "Uses deleted", mcp=[{"server_id": server["id"]}])
    assert client.delete(f"/api/mcp/{server['id']}").status_code == 204
    assert client.get(f"/api/agents/{agent['id']}").json()["mcp"] == []
