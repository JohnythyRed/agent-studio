import json

import httpx
import pytest

from app import custom_tools as ct
from app.config import get_settings
from app.db import SessionLocal
from app.engine.runner import build_runtime
from app.models import Agent

from .conftest import make_room, make_user, rule
from .test_sandbox import sandbox_socket  # noqa: F401  (fixture)

SECRET = "tok-very-secret-123"


@pytest.fixture
def api_mock():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.startswith("/fail"):
            return httpx.Response(500, json={"error": f"bad token {SECRET}"})
        return httpx.Response(
            200,
            json={"data": {"items": [{"id": request.url.path, "q": request.url.params.get("q")}]}, "echo": SECRET},
        )

    ct.TRANSPORT = httpx.MockTransport(handler)
    yield seen
    ct.TRANSPORT = None


def http_body(**over):
    body = {
        "name": "find_items",
        "label": "Najdi položky",
        "description": "Searches the items API.",
        "kind": "http",
        "params": [
            {"name": "id", "type": "string", "required": True, "description": "Item id"},
            {"name": "q", "type": "string"},
            {"name": "limit", "type": "integer"},
        ],
        "config": {
            "method": "GET",
            "url": "https://api.example.com/items/{{id}}",
            "query": [{"name": "q", "value": "{{q}}"}, {"name": "limit", "value": "{{limit}}"}],
            "headers": [{"name": "Authorization", "value": "Bearer {{secret.token}}"}],
            "result_path": "data.items.0",
        },
        "secrets": {"token": SECRET},
        "requires_approval": False,
    }
    return {**body, **over}


def test_http_tool(client, api_mock):
    r = client.post("/api/custom-tools", json=http_body())
    assert r.status_code == 201, r.text
    tool = r.json()
    assert tool["secret_names"] == ["token"] and SECRET not in r.text
    assert tool["schema"]["required"] == ["id"] and tool["schema"]["additionalProperties"] is False

    out = client.post(f"/api/custom-tools/{tool['id']}/test", json={"arguments": {"id": "a/b?c", "q": "x y"}}).json()
    assert out["ok"], out
    req = api_mock[-1]
    # Values in the URL are encoded and cannot change the server; the secret goes only where it was put.
    assert req.url.host == "api.example.com" and req.url.raw_path.startswith(b"/items/a%2Fb%3Fc")
    assert req.url.params["q"] == "x y" and "limit" not in req.url.params
    assert req.headers["authorization"] == f"Bearer {SECRET}"
    assert '"q": "x y"' in out["result"] and SECRET not in out["result"]

    # Invalid arguments never reach the network.
    count = len(api_mock)
    bad = client.post(f"/api/custom-tools/{tool['id']}/test", json={"arguments": {"q": "x"}}).json()
    assert not bad["ok"] and "id" in bad["result"] and len(api_mock) == count
    extra = client.post(f"/api/custom-tools/{tool['id']}/test", json={"arguments": {"id": "1", "evil": 1}}).json()
    assert not extra["ok"]

    # Errors are returned to the model with secrets wiped.
    body = http_body()
    body["config"] = {**body["config"], "url": "https://api.example.com/fail/{{id}}"}
    body.pop("secrets")  # left out = kept
    upd = client.put(f"/api/custom-tools/{tool['id']}", json=body).json()
    assert upd["version"] == 2 and upd["secret_names"] == ["token"]
    failed = client.post(f"/api/custom-tools/{tool['id']}/test", json={"arguments": {"id": "1"}}).json()
    assert not failed["ok"] and "HTTP 500" in failed["result"] and SECRET not in failed["result"]


def test_post_json_and_form(client, api_mock):
    body = http_body(
        name="create_item",
        config={
            "method": "POST",
            "url": "https://api.example.com/items",
            "body_type": "json",
            "body": '{"title": "{{id}}", "count": "{{limit}}", "note": "about {{q}}"}',
        },
        secrets={},
    )
    tool = client.post("/api/custom-tools", json=body).json()
    client.post(f"/api/custom-tools/{tool['id']}/test", json={"arguments": {"id": "A", "limit": 3, "q": "z"}})
    assert json.loads(api_mock[-1].content) == {"title": "A", "count": 3, "note": "about z"}
    body["name"], body["config"] = (
        "form_item",
        {
            "method": "POST",
            "url": "https://api.example.com/items",
            "body_type": "form",
            "form": [{"name": "title", "value": "{{id}}"}],
        },
    )
    tool = client.post("/api/custom-tools", json=body).json()
    client.post(f"/api/custom-tools/{tool['id']}/test", json={"arguments": {"id": "a&admin=1"}})
    assert api_mock[-1].content == b"title=a%26admin%3D1"


@pytest.mark.parametrize(
    ("config", "error"),
    [
        ({"method": "GET", "url": "https://{{id}}.example.com/"}, "server part"),
        ({"method": "GET", "url": "https://user:pw@example.com/"}, "server part"),
        ({"method": "GET", "url": "ftp://example.com/"}, "http"),
        ({"method": "GET", "url": "https://example.com/{{secret.token}}"}, "secrets cannot"),
        ({"method": "GET", "url": "https://example.com/{{nope}}"}, "unknown input"),
        ({"method": "GET", "url": "https://example.com/", "headers": [{"name": "Host", "value": "x"}]}, "Host"),
        ({"method": "TRACE", "url": "https://example.com/"}, "Method"),
        ({"method": "POST", "url": "https://example.com/", "body_type": "json", "body": "{bad"}, "JSON"),
    ],
)
def test_http_definition_is_checked(client, config, error):
    r = client.post("/api/custom-tools", json=http_body(name="checked_tool", config=config))
    assert r.status_code == 400 and error in r.json()["detail"], r.text


def test_names_and_permissions(client, api_mock):
    assert client.post("/api/custom-tools", json=http_body(name="list_files")).status_code == 409
    assert client.post("/api/custom-tools", json=http_body(name="Bad-Name")).status_code == 400
    tool = client.post("/api/custom-tools", json=http_body(name="shared_lookup")).json()
    assert client.post("/api/custom-tools", json=http_body(name="shared_lookup")).status_code == 409

    room = make_room(client, name="Nástrojový", lead={"name": "Bot"})
    lead = room["lead"]
    entry = {"name": f"custom:{tool['id']}"}
    r = client.put(f"/api/agents/{lead['id']}", json={**lead, "tools": [entry]})
    assert r.status_code == 200, r.text
    with SessionLocal() as db:
        rt = build_runtime(db, db.get(Agent, lead["id"]), None)
    names = [t.name for t, _ in rt.tools]
    assert names == ["shared_lookup"] and rt.tools[0][1] is False
    assert client.get(f"/api/custom-tools/{tool['id']}").json()["used_by"][0]["agent_id"] == lead["id"]

    # Someone who may edit the room but not see the tool cannot give it to another agent.
    _, editor = make_user(client, [rule("rooms", "edit", [room["id"]])])
    other = client.post(f"/api/rooms/{room['id']}/agents", json={**lead, "name": "Druhý", "tools": []}).json()
    r = editor.put(f"/api/agents/{other['id']}", json={**other, "tools": [entry]})
    assert r.status_code == 400
    assert editor.get("/api/custom-tools").json() == []
    assert editor.post("/api/custom-tools", json=http_body(name="mine_tool")).status_code == 403
    # ...but keeps it on the agent that already has it.
    assert editor.put(f"/api/agents/{lead['id']}", json={**lead, "tools": [entry]}).status_code == 200

    # Export carries the tool by name; import maps it back.
    exported = client.get(f"/api/rooms/{room['id']}/export").json()
    assert [t["name"] for t in exported["agents"][0]["tools"]] == ["custom:shared_lookup"]
    copy = client.post("/api/rooms/import", json={"data": exported, "name": "Nástrojový kopie"}).json()
    assert client.get(f"/api/agents/{copy['room']['lead_agent_id']}").json()["tools"][0]["name"] == entry["name"]

    # Deleting the tool removes it from agents.
    assert client.delete(f"/api/custom-tools/{tool['id']}").status_code == 204
    assert client.get(f"/api/agents/{lead['id']}").json()["tools"] == []


def test_private_network_is_refused_at_connect(client):
    body = http_body(name="local_probe", config={"method": "GET", "url": "http://localhost:9/admin"}, secrets={})
    tool = client.post("/api/custom-tools", json=body).json()
    out = client.post(f"/api/custom-tools/{tool['id']}/test", json={"arguments": {"id": "1"}}).json()
    assert not out["ok"] and "private network" in out["result"]
    assert ct._blocked("::ffff:127.0.0.1") and ct._blocked("169.254.169.254") and not ct._blocked("93.184.216.34")


def test_python_tool_in_the_sandbox(client, sandbox_socket):  # noqa: F811
    body = {
        "name": "double_it",
        "kind": "python",
        "params": [{"name": "n", "type": "integer", "required": True}],
        "config": {"code": "def run(args):\n    print('log line')\n    return {'double': args['n'] * 2}\n"},
    }
    assert client.post("/api/custom-tools", json={**body, "config": {"code": "x = 1"}}).status_code == 400
    tool = client.post("/api/custom-tools", json=body).json()
    out = client.post(f"/api/custom-tools/{tool['id']}/test", json={"arguments": {"n": 21}}).json()
    assert out["ok"] and '"double": 42' in out["result"] and "log line" in out["result"]
    # Tricky argument text stays data.
    body["params"][0]["type"] = "string"
    body["config"]["code"] = "def run(args):\n    return args['n']\n"
    client.put(f"/api/custom-tools/{tool['id']}", json=body)
    nasty = "'); import os; os.system('id'); ('"
    out = client.post(f"/api/custom-tools/{tool['id']}/test", json={"arguments": {"n": nasty}}).json()
    assert out["ok"] and json.loads(out["result"]) == nasty


def test_python_tool_needs_the_sandbox(client):
    body = {
        "name": "no_sandbox",
        "kind": "python",
        "params": [],
        "config": {"code": "def run(args):\n    return 1\n"},
    }
    tool = client.post("/api/custom-tools", json=body).json()
    settings = get_settings()
    saved, settings.sandbox_socket = settings.sandbox_socket, None
    try:
        out = client.post(f"/api/custom-tools/{tool['id']}/test", json={"arguments": {}}).json()
    finally:
        settings.sandbox_socket = saved
    # Never a fallback to running the code in the app.
    assert not out["ok"] and "sandbox" in out["result"]


def test_private_targets_only_in_trusted_buildings(client):
    from .test_buildings import _building

    b = _building(client, "Nástroje venku")
    user, other = make_user(client, [rule("rooms", "view")])
    r = client.post(f"/api/alpha/buildings/{b['id']}/members", json={"account_id": user["id"], "role_id": "admin"})
    assert r.status_code == 201, r.text
    base = b["prefix"]
    body = http_body(name="lan_tool", config={"method": "GET", "url": "http://192.168.1.10/"}, allow_private=True)
    assert other.post(f"{base}/api/custom-tools", json=body).status_code == 403
    # Without the flag it may exist, but the guard refuses the address when it runs.
    tool = other.post(f"{base}/api/custom-tools", json={**body, "allow_private": False}).json()
    out = other.post(f"{base}/api/custom-tools/{tool['id']}/test", json={"arguments": {"id": "1"}}).json()
    assert not out["ok"] and "private network" in out["result"]
