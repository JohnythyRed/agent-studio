"""E-mail connectors, room records, chat_post and the built-in job-search template."""

import asyncio

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519

from app.channels import base as channel_base
from app.config import get_settings
from app.connectors import email
from app.connectors.tools import EmailSendTool, agent_connector_tools
from app.db import SessionLocal
from app.models import Agent, Connector, Run, Schedule
from app.tools.base import ToolContext, ToolError
from app.tools.chat import ChatPost
from app.tools.records import RecordsFind, RecordsSave

from .conftest import make_room, make_user, rule, run_message


@pytest.fixture()
def outbox():
    email.OUTBOX = []
    yield email.OUTBOX
    email.OUTBOX = None


def ctx_for(room_id: str, run_id: str = "run-x") -> ToolContext:
    ws = get_settings().workspaces_dir / room_id
    ws.mkdir(parents=True, exist_ok=True)
    return ToolContext(workspace=ws, run_id=run_id, agent_id="a", agent_name="A", room_id=room_id)


def test_email_connector(client, outbox):
    body = {
        "name": "email",
        "kind": "email",
        "description": "Můj Gmail",
        "config": {
            "host": "smtp.gmail.com",
            "security": "ssl",
            "username": "jan@example.com",
            "from_name": "Jan Novák",
            "signature": "Jan Novák\n+420 123 456 789",
        },
        "secret": {"password": "app-heslo-123"},
    }
    r = client.post("/api/connectors", json=body)
    assert r.status_code == 201, r.text
    c = r.json()
    assert c["kind"] == "email" and c["has_secret"] and "app-heslo" not in r.text
    assert c["config"]["port"] == 465 and c["config"]["from_address"] == "jan@example.com"
    assert c["config"]["approval"] is True
    assert client.post(f"/api/connectors/{c['id']}/test", json={}).json()["ok"]
    bad = client.post("/api/connectors", json={**body, "name": "email2", "config": {"host": "", "username": "x"}})
    assert bad.status_code == 400

    room = make_room(client, name="Mail room", strategy="single", lead={"name": "Odesílatel"})
    ctx = ctx_for(room["id"])
    (ctx.workspace / "cv").mkdir(exist_ok=True)
    (ctx.workspace / "cv" / "12-acme.pdf").write_bytes(b"%PDF-1.4 demo")
    with SessionLocal() as db:
        tool = EmailSendTool(db.get(Connector, c["id"]))
        agent = db.get(Agent, room["lead"]["id"])
        agent.connectors = [{"connector_id": c["id"], "tools": ["send"]}]
        db.commit()
        ((built, approval),) = agent_connector_tools(db, db.get(Agent, room["lead"]["id"]))
    assert tool.name == "mail_email_send" and built.name == tool.name and approval is True

    out = asyncio.run(
        tool.run(
            {
                "to": ["hr@acme.example"],
                "subject": "Přihláška na pozici Python developer",
                "body": "Dobrý den,\n\nposílám životopis.",
                "attachments": ["cv/12-acme.pdf"],
            },
            ctx,
        )
    )
    assert "Sent to hr@acme.example" in out and "12-acme.pdf" in out
    msg = outbox[-1]["message"]
    assert msg["To"] == "hr@acme.example" and "Jan Novák" in msg["From"] and msg["Message-ID"]
    assert "+420 123 456 789" in msg.get_body(("plain",)).get_content()
    (att,) = list(msg.iter_attachments())
    assert att.get_filename() == "12-acme.pdf" and att.get_content_type() == "application/pdf"

    for args, error in (
        ({"to": ["hr@acme.example"], "subject": "x", "body": "y", "attachments": ["../secret.txt"]}, "outside"),
        ({"to": ["hr@acme.example"], "subject": "x", "body": "y", "attachments": ["chybi.pdf"]}, "does not exist"),
        ({"to": ["ne-adresa"], "subject": "x", "body": "y"}, "not a valid"),
        ({"to": ["hr@acme.example"], "subject": "", "body": "y"}, "subject"),
    ):
        with pytest.raises(ToolError, match=error):
            asyncio.run(tool.run(args, ctx))

    # Only some domains allowed.
    r = client.put(
        f"/api/connectors/{c['id']}", json={**body, "config": {**body["config"], "allowed_domains": "acme.cz"}}
    )
    assert r.status_code == 200 and r.json()["config"]["allowed_domains"] == ["acme.cz"]
    with SessionLocal() as db:
        tool = EmailSendTool(db.get(Connector, c["id"]))
    with pytest.raises(ToolError, match="not allowed"):
        asyncio.run(tool.run({"to": ["boss@jina.example"], "subject": "x", "body": "y"}, ctx))
    assert client.delete(f"/api/connectors/{c['id']}").status_code == 204


def test_records(client):
    room = make_room(client, name="Records room", strategy="single", lead={"name": "Evidence"})
    ctx = ctx_for(room["id"], "run-r1")
    save, find = RecordsSave(), RecordsFind()
    out = asyncio.run(
        save.run(
            {
                "table": "pozice",
                "items": [
                    {"key": "ACME s.r.o. | Python vývojář | Brno", "status": "nová", "data": {"url": "https://a"}},
                    {"key": "Beta | Tester | Praha", "status": "nová", "data": {"score": 5}},
                ],
            },
            ctx,
        )
    )
    assert "2 new" in out and "#1 new" in out and "#2 new" in out
    # The same offer found on another portal: case, accents and punctuation do not matter.
    out = asyncio.run(
        save.run(
            {
                "table": "pozice",
                "items": [{"key": "acme sro | python vyvojar | brno", "data": {"urls": ["https://b"]}}],
            },
            ctx,
        )
    )
    assert "0 new" in out and "#1 updated [nová]" in out
    out = asyncio.run(find.run({"table": "pozice", "numbers": [1]}, ctx))
    assert '"url": "https://a"' in out and '"urls": ["https://b"]' in out
    assert "#2" in asyncio.run(find.run({"table": "pozice", "text": "tester praha"}, ctx))
    assert "No matching" in asyncio.run(find.run({"table": "pozice", "status": ["odesláno"]}, ctx))
    assert "pozice: 2 rows" in asyncio.run(find.run({}, ctx))
    with pytest.raises(ToolError):
        asyncio.run(save.run({"table": "bad table!", "items": [{"key": "x"}]}, ctx))

    # The room's records in the API.
    base = f"/api/rooms/{room['id']}/records"
    (table,) = client.get(base).json()
    assert table["name"] == "pozice" and table["count"] == 2 and table["statuses"] == {"nová": 2}
    rows = client.get(f"{base}/pozice").json()
    assert rows["total"] == 2 and [r["number"] for r in rows["items"]] == [2, 1]
    rid = rows["items"][1]["id"]
    r = client.put(f"{base}/pozice/{rid}", json={"status": "zamítnuto"})
    assert r.status_code == 200 and r.json()["status"] == "zamítnuto"
    assert client.get(f"{base}/pozice", params={"status": "zamítnuto"}).json()["total"] == 1
    csv_text = client.get(f"{base}/pozice/export.csv").text
    assert "number,key,status" in csv_text and "ACME" in csv_text

    # Someone who may only view the room does not see its records.
    _, viewer = make_user(client, [rule("rooms", "view")])
    assert viewer.get(base).status_code == 403
    assert client.delete(f"{base}/pozice/{rid}").status_code == 204
    assert client.delete(f"{base}/pozice").status_code == 204
    assert client.get(base).json() == []


def test_chat_post(client):
    room = make_room(client, name="Chat post room", strategy="single", lead={"name": "Reportér"})
    ctx = ctx_for(room["id"])
    with pytest.raises(ToolError, match="no chat channel"):
        asyncio.run(ChatPost().run({"text": "Report"}, ctx))
    public = (
        ed25519.Ed25519PrivateKey.generate()
        .public_key()
        .public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        .hex()
    )
    ch = client.post(
        f"/api/rooms/{room['id']}/channels",
        json={
            "kind": "discord",
            "config": {"application_id": "APP1", "public_key": public, "post_to": "C42"},
            "secret": {"bot_token": "bot-1"},
        },
    ).json()
    sent = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append((str(request.url), request.content.decode()))
        return httpx.Response(200, json={"id": "1"})

    channel_base.TRANSPORT = httpx.MockTransport(handler)
    try:
        out = asyncio.run(ChatPost().run({"text": "**Nové pozice** – #1 ACME"}, ctx))
        assert "Posted to discord" in out
        assert sent[-1][0].endswith("/channels/C42/messages") and "Nové pozice" in sent[-1][1]
        # A run that came from that channel: its answer goes there anyway.
        conv = client.post(f"/api/rooms/{room['id']}/conversations", json={}).json()
        with SessionLocal() as db:
            run = Run(
                conversation_id=conv["id"], room_id=room["id"], trigger={"kind": "channel", "channel_id": ch["id"]}
            )
            db.add(run)
            db.commit()
            run_id = run.id
        count = len(sent)
        out = asyncio.run(ChatPost().run({"text": "Report"}, ctx_for(room["id"], run_id)))
        assert "skipped" in out and len(sent) == count
    finally:
        channel_base.TRANSPORT = None


def test_job_search_template(client):
    templates = {t["id"]: t for t in client.get("/api/templates", params={"lang": "cs"}).json()}
    assert "builtin-job-search" in templates
    r = client.post("/api/templates/builtin-job-search/rooms", json={"lang": "cs"})
    assert r.status_code == 201, r.text
    room, warnings = r.json()["room"], r.json()["warnings"]
    assert room["strategy"] == "workflow"
    assert any("Životopisy – podklady" in w for w in warnings)  # the knowledge base does not exist yet
    assert any("email" in w for w in warnings)  # nor the e-mail connector
    full = client.get(f"/api/rooms/{room['id']}").json()
    agents = {a["id"]: a for a in client.get(f"/api/rooms/{room['id']}/agents").json()}
    assert len(agents) == 12
    wf = full["config"]["workflow"]
    steps = [n for n in wf["nodes"] if n["type"] == "agent"]
    assert len(steps) == 12 and all(n["data"]["agent_id"] in agents for n in steps)
    names = {v["name"] for v in full["config"]["variables"]}
    assert {"lokalita", "obor", "role", "plat", "seniorita", "min_shod", "report_max"} <= names
    with SessionLocal() as db:
        (schedule,) = db.query(Schedule).filter(Schedule.room_id == room["id"]).all()
        assert schedule.trigger == {"type": "weekly", "days": [0], "time": "19:00"}
        assert not schedule.enabled and schedule.prompt.startswith("hledat")
        # Run it offline: every agent on the demo model.
        for a in db.query(Agent).filter(Agent.room_id == room["id"]):
            a.provider, a.model = "mock", "demo"
        db.commit()

    # Export → import keeps the workflow (agents travel by position).
    exported = client.get(f"/api/rooms/{room['id']}/export").json()
    ref = next(n for n in exported["room"]["config"]["workflow"]["nodes"] if n["id"] == "cv")
    assert "agent_id" not in ref["data"] and isinstance(ref["data"]["agent"], int)
    r = client.post("/api/rooms/import", json={"data": exported, "name": "Hledání práce – kopie"})
    assert r.status_code == 201, r.text
    copy = client.get(f"/api/rooms/{r.json()['room']['id']}").json()
    assert copy["strategy"] == "workflow" and len(copy["config"]["workflow"]["nodes"]) == len(wf["nodes"])

    def started(events):
        return {e["data"].get("label") for e in events if e["type"] == "agent_started"}

    _, _, events = run_message(client, room["id"], "Ahoj, co umíš?")
    assert "Koordinátor" in started(events) and "Report" not in started(events)
    _, _, events = run_message(client, room["id"], "hlásit: 3, 5 – zdůraznit vedení týmu")
    labels = started(events)
    assert {"Rozbor vybraných pozic", "Životopisy", "Motivační dopisy", "Kontrola faktů", "Odeslání"} <= labels
    assert "Koordinátor" not in labels
