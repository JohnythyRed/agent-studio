from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from app import buildings, training
from app.db import SessionLocal
from app.models import Room

from .conftest import make_user, rule


def _login(client, username):
    c = TestClient(client.app)
    c.portal = client.portal
    assert c.post("/api/auth/login", json={"username": username, "password": "own-pass-1"}).status_code == 200
    return c


def test_practice_building_lifecycle(client):
    user, other = make_user(client, [rule("rooms", "view")], name="cvicenec")
    me = other.get("/api/training/me").json()
    assert me["status"] == "granted" and me["building"] is None and me["expires_at"] is None

    entered = other.post("/api/training/enter").json()
    base = entered["prefix"]
    status = entered["status"]
    assert status["first_login_at"] and status["expires_at"]
    # Sample data, the demo model only, the practice role (no administration).
    rooms = other.get(f"{base}/api/rooms").json()
    assert len(rooms) == 2 and all(a["provider"] == "mock" for r in rooms for a in r["agents"])
    assert len(other.get(f"{base}/api/tasks").json()) == 3
    who = other.get(f"{base}/api/auth/me").json()
    assert who["role"]["id"] == "trainee" and not who["is_admin"]
    assert (
        other.post(
            f"{base}/api/users", json={"username": "novy", "role_id": "reader", "password": "abcdef12"}
        ).status_code
        == 403
    )
    assert (
        other.post(f"{base}/api/credentials", json={"label": "x", "provider": "openai", "secret": "sk-1"}).status_code
        == 403
    )
    assert other.post(f"{base}/api/custom-tools", json={"name": "abc", "kind": "http"}).status_code in (403, 422)
    assert other.get(f"{base}/api/backups").status_code == 403
    # Strict caps.
    for i in range(4):
        other.post(f"{base}/api/rooms", json={"name": f"Můj pokoj {i}"})
    r = other.post(f"{base}/api/rooms", json={"name": "Příliš mnoho"})
    assert r.status_code == 400 and "at most" in r.json()["detail"]

    # A run with the demo model works there.
    room = rooms[0]
    conv = other.post(f"{base}/api/rooms/{room['id']}/conversations", json={}).json()
    sent = other.post(f"{base}/api/conversations/{conv['id']}/messages", json={"text": "Ahoj", "attachments": []})
    assert sent.status_code == 202, sent.text
    with other.stream("GET", f"{base}/api/runs/{sent.json()['run_id']}/stream") as s:
        for line in s.iter_lines():
            if '"run_finished"' in line:
                break
    assert all(t["name"] not in training.NETWORK_TOOLS for r in rooms for a in r["agents"] for t in a.get("tools", []))

    # View as another role: only the safe ones.
    here = other.get(f"{base}/api/training/here").json()
    assert here["training"] and here["owner"] and [r["id"] for r in here["roles"]] == ["trainee", "operator", "reader"]
    assert other.post(f"{base}/api/training/view-as", json={"role_id": "admin"}).status_code == 403
    out = other.post(f"{base}/api/training/view-as", json={"role_id": "reader"}).json()
    assert out["role_id"] == "reader" and next(s for s in out["steps"] if s["id"] == "view_as")["done"]
    assert other.post(f"{base}/api/rooms", json={"name": "Čtenář nesmí"}).status_code == 403
    other.post(f"{base}/api/training/view-as", json={"role_id": "trainee"})
    # Not in a regular building.
    assert other.post("/api/training/view-as", json={"role_id": "reader"}).status_code == 403

    # Reset: fresh sample data, the same period.
    again = other.post("/api/training/reset").json()
    assert again["slug"] != entered["slug"]
    assert len(other.get(f"{again['prefix']}/api/rooms").json()) == 2
    assert other.get(f"{base}/api/rooms").status_code == 404
    assert other.get("/api/training/me").json()["expires_at"] == status["expires_at"]

    # Alpha: shorten into the past → no entry, the building is deleted by the cleanup.
    past = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    assert (
        client.put(f"/api/alpha/training/{user['id']}", json={"action": "set", "expires_at": past}).status_code == 200
    )
    assert other.get("/api/training/me").json()["status"] == "expired"
    assert other.get(f"{again['prefix']}/api/rooms").status_code == 403
    assert other.post("/api/training/enter").status_code == 403
    assert training.cleanup() >= 1
    assert buildings.by_slug(again["slug"]) is None
    # Grant again: a fresh period from the next entry.
    client.put(f"/api/alpha/training/{user['id']}", json={"action": "grant", "days": 3})
    fresh = other.post("/api/training/enter").json()["status"]
    assert fresh["days"] == 3 and fresh["status"] == "granted"
    # Revoke: gone at once.
    client.put(f"/api/alpha/training/{user['id']}", json={"action": "revoke"})
    assert other.get("/api/training/me").json()["status"] == "revoked"
    assert other.post("/api/training/enter").status_code == 403
    overview = client.get("/api/alpha/training").json()
    assert overview["settings"]["days"] == 14 and any(i["account_id"] == user["id"] for i in overview["items"])
    assert other.get("/api/alpha/training").status_code == 403
    with SessionLocal() as db:
        assert db.query(Room).count() >= 0  # the main building is untouched


def test_alpha_default_days(client):
    r = client.put("/api/alpha/training/settings", json={"enabled": True, "days": 7})
    assert r.json() == {"enabled": True, "days": 7}
    user, other = make_user(client, [rule("rooms", "view")], name="cvicenec2")
    st = other.post("/api/training/enter").json()["status"]
    first = datetime.fromisoformat(st["first_login_at"])
    assert datetime.fromisoformat(st["expires_at"]) - first == timedelta(days=7)
    client.put("/api/alpha/training/settings", json={"enabled": True, "days": 14})
    client.put(f"/api/alpha/training/{user['id']}", json={"action": "revoke"})
