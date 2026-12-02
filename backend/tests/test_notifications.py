import json
from datetime import UTC, datetime, timedelta

import pytest

from app import notifications as center

from .conftest import finished, make_room, make_user, rule, run_message
from .test_tasks import wait_status


@pytest.fixture
def outbox():
    center.SYNC, center.OUTBOX = True, []
    yield center.OUTBOX
    center.SYNC, center.OUTBOX = False, None


def _items(c, **params):
    return c.get("/api/notifications", params=params).json()


def test_run_failed_and_read(client, outbox):
    lead = {"name": "Limited", "tools": [{"name": "list_files"}]}
    room = make_room(client, strategy="single", limits={"max_tokens": 10}, lead=lead)
    _, _, events = run_message(client, room["id"])
    assert finished(events)["status"] == "limit_reached"
    data = _items(client)
    failed = [n for n in data["items"] if n["kind"] == "run_failed"]
    assert failed and failed[0]["room_id"] == room["id"] and not failed[0]["read"]
    assert failed[0]["link"].startswith(f"/rooms/{room['id']}/c/")
    assert data["unread"] >= 1
    client.post("/api/notifications/read", json={"ids": [failed[0]["id"]]})
    assert all(n["read"] for n in _items(client)["items"] if n["id"] == failed[0]["id"])
    assert client.post("/api/notifications/read", json={"all": True}).json()["unread"] == 0
    assert client.delete(f"/api/notifications/{failed[0]['id']}").status_code == 204


def test_task_notifications_follow_preferences(client, outbox):
    room = make_room(client, name="Upozornění", lead={"name": "Bot"})
    author, author_c = make_user(client, [rule("rooms", "use", [room["id"]])])
    task = author_c.post("/api/tasks", json={"room_id": room["id"], "title": "Zpráva pro klienta"}).json()
    # Ready for review: the author and whoever started it hear about it.
    client.post(f"/api/tasks/{task['id']}/start")
    wait_status(client, task["id"], ("review",))
    mine = _items(author_c)["items"]
    assert [n["kind"] for n in mine] == ["task_review"] and mine[0]["link"] == f"/tasks?task={task['id']}"
    assert any(n["kind"] == "task_review" for n in _items(client)["items"])

    # The author moves notes to e-mail only; the building has e-mail set up.
    prefs = author_c.get("/api/me/notifications").json()
    assert prefs["prefs"]["task_comment"] == ["inapp"] and not prefs["email_available"]
    assert author_c.put("/api/me/notifications", json={"email": "nope"}).status_code == 400
    r = author_c.put("/api/me/notifications", json={"email": "autor@example.com", "prefs": {"task_comment": ["email"]}})
    assert r.status_code == 200 and r.json()["prefs"]["task_comment"] == ["email"]
    assert author_c.put("/api/me/notifications", json={"prefs": {"x": ["inapp"]}}).status_code == 400
    smtp = {"enabled": True, "host": "smtp.example.com", "port": 587, "from_addr": "bot@example.com", "password": "pw"}
    assert author_c.put("/api/settings/smtp", json=smtp).status_code == 403
    saved = client.put("/api/settings/smtp", json=smtp).json()
    assert saved["has_password"] and "password" not in saved
    assert author_c.get("/api/me/notifications").json()["email_available"]

    client.post(f"/api/tasks/{task['id']}/comments", json={"text": "Prosím doplň ceny."})
    assert outbox and outbox[-1]["to"] == "autor@example.com" and "Prosím doplň ceny." in outbox[-1]["text"]
    assert not any(n["kind"] == "task_comment" for n in _items(author_c)["items"])
    # Your own note does not notify you.
    count = len(outbox)
    author_c.post(f"/api/tasks/{task['id']}/comments", json={"text": "Moje poznámka"})
    assert len(outbox) == count
    # Turning a kind off silences it.
    author_c.put("/api/me/notifications", json={"prefs": {"task_done": []}})
    client.post(f"/api/tasks/{task['id']}/review", json={"approve": True})
    assert not any(n["kind"] == "task_done" for n in _items(author_c)["items"])


def test_due_reminders_once_a_day(client, outbox):
    room = make_room(client, name="Termíny", lead={"name": "Bot"})
    today = datetime.now(UTC).date()

    def task(title, days):
        due = (today + timedelta(days=days)).isoformat()
        return client.post("/api/tasks", json={"room_id": room["id"], "title": title, "due_date": due}).json()

    late = task("Pozdě", -2)
    task("Zítra", 1)
    task("Později", 5)
    assert center.due_tick(today) >= 2  # other tests leave due tasks too
    assert center.due_tick(today) == 0  # the same day: nothing new
    titles = [n["title"] for n in _items(client, kind="task_due")["items"]]
    assert any("Pozdě" in t for t in titles) and any("Zítra" in t for t in titles)
    assert center.due_tick(today + timedelta(days=1)) >= 1  # still late the next day
    assert late["id"]


def test_chat_direct_messages(client, outbox):
    import httpx

    from app.channels import base as channel_base
    from app.db import SessionLocal
    from app.models import Channel, ChannelIdentity
    from app.security import encrypt_secret

    room = make_room(client, name="Chatový")
    me = client.get("/api/auth/me").json()
    sent = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append((str(request.url), request.content.decode()))
        if "users/@me/channels" in str(request.url):
            return httpx.Response(200, json={"id": "dm-1"})
        return httpx.Response(200, json={"ok": True, "ts": "1", "id": "1"})

    channel_base.TRANSPORT = httpx.MockTransport(handler)
    try:
        with SessionLocal() as db:
            for kind, secret in (
                ("slack", {"bot_token": "xoxb", "signing_secret": "s"}),
                ("discord", {"bot_token": "t"}),
            ):
                db.add(
                    Channel(
                        room_id=room["id"], kind=kind, name=kind, config={}, secret=encrypt_secret(json.dumps(secret))
                    )
                )
                db.add(ChannelIdentity(user_id=me["id"], kind=kind, team_id="T", external_user_id=f"{kind}-me"))
            db.commit()
        client.put("/api/me/notifications", json={"prefs": {"task_comment": ["chat"]}})
        _, other = make_user(client, [rule("rooms", "use", [room["id"]])])
        task = client.post("/api/tasks", json={"room_id": room["id"], "title": "Chat úkol"}).json()
        other.post(f"/api/tasks/{task['id']}/comments", json={"text": "Ahoj z druhé strany"})
        assert any("slack.com" in url and "slack-me" in body and "Ahoj z druhé strany" in body for url, body in sent)
        assert any(url.endswith("/channels/dm-1/messages") and "Ahoj" in body for url, body in sent)
    finally:
        channel_base.TRANSPORT = None
        client.put("/api/me/notifications", json={"prefs": {"task_comment": ["inapp"]}})
