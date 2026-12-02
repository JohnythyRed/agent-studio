import asyncio
from datetime import UTC, datetime

from app.db import SessionLocal
from app.models import Schedule
from app.scheduler import next_run, scheduler

from .conftest import make_room


def wait_finished(client, run_id, timeout=20):
    for _ in range(timeout * 10):
        run = client.get(f"/api/runs/{run_id}").json()["run"]
        if run["status"] != "running":
            return run
        asyncio.run(asyncio.sleep(0.1))
    raise AssertionError("run did not finish")


def test_next_run_calculation():
    after = datetime(2026, 3, 28, 12, 0, tzinfo=UTC)  # Saturday, DST starts on Sunday 29 March
    daily = next_run({"type": "daily", "time": "08:30"}, "Europe/Prague", after)
    assert daily == datetime(2026, 3, 29, 6, 30, tzinfo=UTC)  # 08:30 CEST = 06:30 UTC
    weekly = next_run({"type": "weekly", "days": [0, 4], "time": "07:00"}, "Europe/Prague", after)
    assert weekly == datetime(2026, 3, 30, 5, 0, tzinfo=UTC)  # Monday 07:00 CEST
    assert next_run({"type": "interval", "minutes": 30}, "UTC", after) == datetime(2026, 3, 28, 12, 30, tzinfo=UTC)
    assert next_run({"type": "manual"}, "UTC", after) is None


def test_crud_and_validation(client):
    room = make_room(client, strategy="single", lead={"name": "Bot"})
    url = f"/api/rooms/{room['id']}/schedules"
    for bad in ({"type": "interval", "minutes": 1}, {"type": "daily", "time": "25:00"}, {"type": "weekly", "days": []}):
        assert client.post(url, json={"name": "x", "trigger": bad}).status_code == 400
    assert client.post(url, json={"name": "x", "timezone": "Mars/Base"}).status_code == 400
    s = client.post(
        url, json={"name": "Ranní přehled", "prompt": "Shrň novinky", "trigger": {"type": "daily", "time": "7:05"}}
    )
    assert s.status_code == 201, s.text
    s = s.json()
    assert s["trigger"] == {"type": "daily", "time": "07:05"} and s["next_run_at"] and not s["webhook"]
    off = client.put(f"/api/schedules/{s['id']}", json={**s, "enabled": False}).json()
    assert off["next_run_at"] is None
    assert [x["id"] for x in client.get(url).json()] == [s["id"]]
    assert client.delete(f"/api/schedules/{s['id']}").status_code == 204


def test_run_now_new_and_ongoing_conversations(client):
    room = make_room(client, strategy="single", lead={"name": "Bot"})
    url = f"/api/rooms/{room['id']}/schedules"
    s = client.post(url, json={"name": "Nový", "prompt": "Ahoj", "trigger": {"type": "manual"}}).json()
    first = client.post(f"/api/schedules/{s['id']}/run").json()
    wait_finished(client, first["run_id"])
    second = client.post(f"/api/schedules/{s['id']}/run").json()
    run = wait_finished(client, second["run_id"])
    assert run["trigger"]["kind"] == "manual" and run["trigger"]["name"] == "Nový"
    convs = [c for c in client.get(f"/api/rooms/{room['id']}/conversations").json() if "Nový" in c["title"]]
    assert len(convs) == 2  # "new": a conversation per run

    o = client.post(
        url, json={"name": "Deník", "prompt": "Pokračuj", "trigger": {"type": "manual"}, "conversation_mode": "ongoing"}
    ).json()
    r1 = client.post(f"/api/schedules/{o['id']}/run").json()
    wait_finished(client, r1["run_id"])
    r2 = client.post(f"/api/schedules/{o['id']}/run").json()
    wait_finished(client, r2["run_id"])
    conv_id = r2["schedule"]["conversation_id"]
    assert conv_id and r1["schedule"]["conversation_id"] == conv_id
    assert len(client.get(f"/api/conversations/{conv_id}").json()["runs"]) == 2


def test_webhook(client):
    room = make_room(client, strategy="single", lead={"name": "Bot"})
    s = client.post(
        f"/api/rooms/{room['id']}/schedules", json={"name": "Hook", "prompt": "Zpracuj", "trigger": {"type": "manual"}}
    ).json()
    hook = client.post(f"/api/schedules/{s['id']}/webhook").json()
    assert hook["schedule"]["webhook"] and hook["token"].endswith(hook["schedule"]["webhook_hint"])
    with SessionLocal() as db:
        assert hook["token"] not in (db.get(Schedule, s["id"]).webhook_token_hash or "")  # only a hash is stored

    anon = client.__class__(client.app)  # no session cookie: webhooks do not need a login
    assert anon.post(f"/api/hooks/{s['id']}/wrong-token", json={}).status_code == 404
    r = anon.post(hook["path"], json={"order": 42, "customer": "Novák"})
    assert r.status_code == 202, r.text
    run = wait_finished(client, r.json()["run_id"])
    assert run["trigger"]["kind"] == "webhook"
    conv = client.get(f"/api/conversations/{run['conversation_id']}").json()
    assert '"customer": "Novák"' in conv["messages"][0]["content"]

    client.delete(f"/api/schedules/{s['id']}/webhook")
    assert anon.post(hook["path"], json={}).status_code == 404


def test_scheduler_tick_fires_due_schedules(client):
    room = make_room(client, strategy="single", lead={"name": "Bot"})
    client.post(
        f"/api/rooms/{room['id']}/schedules",
        json={"name": "Každou hodinu", "trigger": {"type": "interval", "minutes": 60}},
    ).json()
    later = datetime.now(UTC).replace(microsecond=0)
    later = later.replace(year=later.year + 1)
    # Run the tick on the app's event loop, as the background scheduler would.
    started = client.portal.call(scheduler.tick, later)
    assert len(started) == 1
    wait_finished(client, started[0])
    after = client.get(f"/api/rooms/{room['id']}/schedules").json()[0]
    assert after["last_run_id"] == started[0] and after["last_status"] == "started"
    assert datetime.fromisoformat(after["next_run_at"]).replace(tzinfo=UTC) > later


def test_ownerless_schedule_is_adopted_on_edit(client):
    # A schedule imported with a room template has no owner: it cannot run until someone edits it.
    room = make_room(client, strategy="single", lead={"name": "Bot"})
    s = client.post(
        f"/api/rooms/{room['id']}/schedules", json={"name": "Import", "prompt": "Ahoj", "trigger": {"type": "manual"}}
    ).json()
    with SessionLocal() as db:
        db.get(Schedule, s["id"]).user_id = ""  # as an imported room leaves it
        db.commit()
    assert client.post(f"/api/schedules/{s['id']}/run").status_code == 403
    body = {"name": "Import", "prompt": "Ahoj", "trigger": {"type": "manual"}}
    assert client.put(f"/api/schedules/{s['id']}", json=body).status_code == 200
    run = client.post(f"/api/schedules/{s['id']}/run").json()
    assert wait_finished(client, run["run_id"])["status"] == "completed"
