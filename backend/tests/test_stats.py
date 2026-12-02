from datetime import UTC, datetime, timedelta

import pytest

from app import notifications as center
from app.db import SessionLocal
from app.models import EvalRun, EvalSet

from .conftest import finished, make_room, run_message


@pytest.fixture
def sync_notify():
    center.SYNC, center.OUTBOX = True, []
    yield
    center.SYNC, center.OUTBOX = False, None


def test_room_and_agent_stats(client):
    room = make_room(client, name="Statistiky", lead={"name": "Bot", "tools": [{"name": "list_files"}]})
    _, run_id, events = run_message(client, room["id"])
    assert finished(events)["status"] == "completed"
    client.put(f"/api/runs/{run_id}/rating", json={"rating": 4})
    data = client.get("/api/stats", params={"room_id": room["id"], "days": 7}).json()
    row = data["rooms"][0]
    assert row["room_id"] == room["id"] and row["runs"] == 1 and row["success_rate"] == 1.0
    assert row["rating_avg"] == 4 and row["avg_duration_s"] is not None
    assert row["tool_calls"] >= 1 and row["tool_error_rate"] is not None
    agent = data["agents"][0]
    assert agent["agent_id"] == room["lead"]["id"] and agent["runs"] == 1
    assert len(data["daily"]) == 8 and sum(d["runs"] for d in data["daily"]) == 1
    assert data["totals"]["runs"] == 1
    assert client.get("/api/stats", params={"room_id": "nope"}).status_code == 404


def test_floor_budget_stops_runs(client):
    floor = client.post("/api/floors", json={"name": "Rozpočtové"}).json()
    room = make_room(client, name="Na patře", lead={"name": "Bot"})
    client.put(f"/api/rooms/{room['id']}/floor", json={"floor_id": floor["id"]})
    r = client.put(f"/api/floors/{floor['id']}", json={"name": "Rozpočtové", "budget_usd": 0})
    assert r.status_code == 200 and r.json()["budget_usd"] == 0 and r.json()["spent_month_usd"] == 0
    _, _, events = run_message(client, room["id"])
    assert finished(events)["status"] == "limit_reached"
    # Renaming without the field keeps the budget; null removes it.
    assert client.put(f"/api/floors/{floor['id']}", json={"name": "Rozpočtové 2"}).json()["budget_usd"] == 0
    client.put(f"/api/floors/{floor['id']}", json={"name": "Rozpočtové 2", "budget_usd": None})
    _, _, events = run_message(client, room["id"])
    assert finished(events)["status"] == "completed"
    floors = client.get("/api/stats").json()["floors"]
    assert any(f["floor_id"] == floor["id"] for f in floors)


def test_eval_regression_notifies(client, sync_notify):
    room = make_room(client, name="Regrese")
    now = datetime.now(UTC)
    with SessionLocal() as db:
        s = EvalSet(room_id=room["id"], name="Sada regrese")
        db.add(s)
        db.flush()
        good = EvalRun(
            set_id=s.id,
            room_id=room["id"],
            status="completed",
            started_at=now - timedelta(days=1),
            summary={"cases": 4, "done": 4, "passed": 4, "avg_score": 9},
        )
        bad = EvalRun(
            set_id=s.id,
            room_id=room["id"],
            status="completed",
            started_at=now,
            summary={"cases": 4, "done": 4, "passed": 2, "avg_score": 6},
        )
        db.add_all([good, bad])
        db.commit()
        bad_id, set_id = bad.id, s.id
    center.eval_finished(bad_id)
    items = client.get("/api/notifications", params={"kind": "eval_regression"}).json()["items"]
    assert items and "100% → 50%" in items[0]["body"] and items[0]["link"].endswith("/evals")
    trend = next(e for e in client.get("/api/stats").json()["evals"] if e["set_id"] == set_id)
    assert trend["regression"] and len(trend["points"]) == 2
