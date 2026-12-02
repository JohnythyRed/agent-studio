import hashlib
import hmac
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from .conftest import finished, make_room, make_user, rule, run_message

SCHEMA = {
    "type": "object",
    "properties": {"title": {"type": "string"}, "score": {"type": "integer", "minimum": 1}},
    "required": ["title", "score"],
}


@pytest.fixture(scope="module")
def receiver():
    """A local HTTP server collecting webhook deliveries."""
    got = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            got.append({"headers": dict(self.headers), "body": body, "path": self.path})
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", got
    server.shutdown()


def wait_for(got, path, timeout=10):
    for _ in range(timeout * 20):
        hits = [g for g in got if g["path"] == path]
        if hits:
            return hits
        time.sleep(0.05)
    raise AssertionError(f"no delivery to {path}")


def verify(hit, secret):
    ts = hit["headers"]["X-AgentStudio-Timestamp"]
    expected = "sha256=" + hmac.new(secret.encode(), ts.encode() + b"." + hit["body"], hashlib.sha256).hexdigest()
    assert hmac.compare_digest(hit["headers"]["X-AgentStudio-Signature"], expected)


def test_structured_output(client):
    room = make_room(client, name="JSON", strategy="single", lead={"name": "Bot"})
    bad = client.put(f"/api/rooms/{room['id']}", json={**room, "config": {"output": {"schema": {"type": "nope"}}}})
    assert bad.status_code == 400
    room = client.put(f"/api/rooms/{room['id']}", json={**room, "config": {"output": {"schema": SCHEMA}}}).json()
    _, run_id, events = run_message(client, room["id"], "Ohodnoť nápad")
    done = finished(events)
    assert done["status"] == "completed" and done["output"] == {"title": "demo", "score": 1}
    assert json.loads(done["answer"]) == {"title": "demo", "score": 1}
    assert client.get(f"/api/runs/{run_id}").json()["run"]["output"]["score"] == 1


def test_room_webhook_and_callback(client, receiver):
    base, got = receiver
    room = make_room(client, name="Hooks", strategy="single", lead={"name": "Bot"})
    created = client.post(f"/api/rooms/{room['id']}/webhooks", json={"url": f"{base}/room", "name": "CRM"}).json()
    secret = created["secret"]
    assert secret.startswith("whsec_")
    listed = client.get(f"/api/rooms/{room['id']}/webhooks").json()
    assert "secret" not in listed[0] and listed[0]["secret_hint"].endswith(secret[-4:])

    conv = client.post(f"/api/rooms/{room['id']}/conversations", json={}).json()
    body = {"text": "Ahoj", "callback_url": f"{base}/cb", "callback_secret": "my-callback-secret"}
    r = client.post(f"/api/conversations/{conv['id']}/messages", json=body)
    assert r.status_code == 202, r.text
    run_id = r.json()["run_id"]

    hit = wait_for(got, "/room")[0]
    verify(hit, secret)
    payload = json.loads(hit["body"])
    assert payload["event"] == "run_finished" and payload["run"]["id"] == run_id
    assert payload["run"]["status"] == "completed" and payload["answer"] and payload["room"]["name"] == "Hooks"
    cb = wait_for(got, "/cb")[0]
    verify(cb, "my-callback-secret")
    assert json.loads(cb["body"])["run"]["id"] == run_id
    for _ in range(100):
        if client.get(f"/api/rooms/{room['id']}/webhooks").json()[0]["last_status"]:
            break
        time.sleep(0.05)
    assert client.get(f"/api/rooms/{room['id']}/webhooks").json()[0]["last_status"].startswith("200")

    test = client.post(f"/api/webhooks/{created['id']}/test").json()
    assert test["ok"]
    assert client.post(f"/api/rooms/{room['id']}/webhooks", json={"url": "ftp://example.com"}).status_code == 400


def test_approval_webhook(client, receiver):
    base, got = receiver
    room = make_room(
        client,
        name="Approve",
        strategy="single",
        lead={"name": "Writer", "tools": [{"name": "write_file", "require_approval": True}]},
    )
    client.post(f"/api/rooms/{room['id']}/webhooks", json={"url": f"{base}/approve", "events": ["approval_required"]})

    def approve(event, run_id):
        if event["type"] == "approval_required":
            client.post(f"/api/runs/{run_id}/approvals/{event['data']['approval_id']}", json={"approved": True})

    run_message(client, room["id"], "Zapiš poznámku", on_event=approve)
    payload = json.loads(wait_for(got, "/approve")[0]["body"])
    assert payload["event"] == "approval_required" and payload["notification"]["tool"] == "write_file"


def test_webhook_permissions(client, receiver):
    base, _ = receiver
    room = make_room(client, name="Guarded", strategy="single", lead={"name": "Bot"})
    _, op = make_user(client, [rule("rooms", "use", [room["id"]])])
    assert op.get(f"/api/rooms/{room['id']}/webhooks").status_code == 403
    assert op.post(f"/api/rooms/{room['id']}/webhooks", json={"url": f"{base}/x"}).status_code == 403
    conv = op.post(f"/api/rooms/{room['id']}/conversations", json={}).json()
    r = op.post(f"/api/conversations/{conv['id']}/messages", json={"text": "x", "callback_url": f"{base}/op"})
    assert r.status_code == 400  # private address only for room editors
