import os
import tempfile

# Isolated data directory, set before the app is imported.
os.environ["AGENT_STUDIO_DATA_DIR"] = tempfile.mkdtemp(prefix="agent-studio-test-")
os.environ["AGENT_STUDIO_PLUGINS_DIR"] = tempfile.mkdtemp(prefix="agent-studio-plugins-")
for var in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY"):
    os.environ.pop(var, None)

import json  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

PASSWORD = "test-password"


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        assert c.post("/api/auth/setup", json={"password": PASSWORD}).status_code == 200
        yield c


def agent_body(name, **kw):
    return {"name": name, "system_prompt": f"You are {name}.", "provider": "mock", "model": "demo", **kw}


def make_agent(client, room_id, name, **kw):
    r = client.post(f"/api/rooms/{room_id}/agents", json=agent_body(name, **kw))
    assert r.status_code == 201, r.text
    return r.json()


def make_room(client, lead=None, members=(), **kw):
    """A room (with its automatic manager). `lead` reconfigures the manager, `members` adds agents.

    Returns the room with two extra keys: "lead" and "members" (the agent objects).
    """
    body = {"name": "Room", **kw}
    r = client.post("/api/rooms", json=body)
    if r.status_code == 409:  # room names are unique; tests reuse a few, so number the repeats
        _counter["n"] += 1
        r = client.post("/api/rooms", json={**body, "name": f"{body['name']} #{_counter['n']}"})
    assert r.status_code == 201, r.text
    room = r.json()
    manager_id = room["lead_agent_id"]
    if lead is not None:
        body = agent_body(**lead) if "name" in lead else agent_body("Manager", **lead)
        r = client.put(f"/api/agents/{manager_id}", json=body)
        assert r.status_code == 200, r.text
    room["lead"] = client.get(f"/api/agents/{manager_id}").json()
    room["members"] = [make_agent(client, room["id"], **m) for m in members]
    return room


def run_message(client, room_id, text="Napiš plán.", on_event=None, attachments=None):
    """Send a message and collect all events of the run until it finishes."""
    conv = client.post(f"/api/rooms/{room_id}/conversations", json={}).json()
    body = {"text": text, "attachments": attachments or []}
    r = client.post(f"/api/conversations/{conv['id']}/messages", json=body)
    assert r.status_code == 202, r.text
    run_id = r.json()["run_id"]
    events = []
    with client.stream("GET", f"/api/runs/{run_id}/stream") as s:
        for line in s.iter_lines():
            if not line.startswith("data: ") or line == "data: {}":
                continue
            event = json.loads(line[6:])
            events.append(event)
            if on_event:
                on_event(event, run_id)
            if event["type"] == "run_finished":
                break
    return conv, run_id, events


def finished(events):
    return next(e for e in events if e["type"] == "run_finished")["data"]


_counter = {"n": 0}


def make_user(client, rules, *, is_admin_role=False, limits=None, name=None):
    """A user with a fresh role holding `rules`; returns (user, logged-in TestClient)."""
    _counter["n"] += 1
    n = _counter["n"]
    role_id = "admin"
    if not is_admin_role:
        r = client.post("/api/roles", json={"name": f"role-{n}", "rules": rules, "limits": limits or {}})
        assert r.status_code == 201, r.text
        role_id = r.json()["id"]
    username = name or f"user{n}"
    r = client.post("/api/users", json={"username": username, "role_id": role_id, "password": "temp-pass1"})
    assert r.status_code == 201, r.text
    user = r.json()
    other = TestClient(client.app)
    other.portal = client.portal  # share the app's event loop (background runs live there)
    assert other.post("/api/auth/login", json={"username": username, "password": "temp-pass1"}).status_code == 200
    # First login: the temporary password has to be changed.
    assert other.get("/api/rooms").status_code == 403
    r = other.post("/api/auth/password", json={"current": "temp-pass1", "new": "own-pass-1"})
    assert r.status_code == 200, r.text
    return user, other


def rule(area, level, ids=None):
    return {"area": area, "level": level, "scope": "selected" if ids else "all", "ids": ids or []}
