"""Shared building blocks of the business rooms: shared record tables, polite web access, SearXNG search."""

import asyncio

import httpx
import pytest

from app import webpolicy
from app.config import get_settings
from app.tools.base import ToolContext, ToolError
from app.tools.records import RecordsFind, RecordsSave
from app.tools.web import FetchUrl, WebSearch

from .conftest import make_room


def ctx_for(room_id: str) -> ToolContext:
    ws = get_settings().workspaces_dir / room_id
    ws.mkdir(parents=True, exist_ok=True)
    return ToolContext(workspace=ws, run_id="run-b", agent_id="a", agent_name="A", room_id=room_id)


def test_sub_rooms_share_the_top_rooms_tables(client):
    top = make_room(client, name="Obchod")
    search = make_room(client, name="Hledání zakázek", parent_room_id=top["id"])
    check = make_room(client, name="Prověrka", parent_room_id=search["id"])  # two levels down
    other = make_room(client, name="Jiný pokoj")

    saved = asyncio.run(
        RecordsSave().run(
            {"table": "leady", "items": [{"key": "Kavárna U Mostu | Plzeň", "status": "nový", "data": {"ico": "1"}}]},
            ctx_for(search["id"]),
        )
    )
    assert "1 new" in saved
    # the check room sees the lead and moves it on
    found = asyncio.run(RecordsFind().run({"table": "leady"}, ctx_for(check["id"])))
    assert "Kavárna U Mostu" in found
    asyncio.run(
        RecordsSave().run(
            {"table": "leady", "items": [{"key": "kavarna u mostu | PLZEN", "status": "zelená"}]}, ctx_for(check["id"])
        )
    )
    # one row, stored at the top room; the API of any room of the tree shows it
    for room in (top, search, check):
        rows = client.get(f"/api/rooms/{room['id']}/records/leady").json()
        assert rows["total"] == 1 and rows["items"][0]["status"] == "zelená"
    assert client.get(f"/api/rooms/{other['id']}/records/leady").json()["total"] == 0
    assert "This room has no records" in asyncio.run(RecordsFind().run({}, ctx_for(other["id"])))

    pdf = client.get(f"/api/rooms/{check['id']}/records/leady/export.pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    csv = client.get(f"/api/rooms/{check['id']}/records/leady/export.csv")
    assert "Kavárna U Mostu" in csv.text


@pytest.fixture()
def fake_web(monkeypatch):
    """A fake internet: robots.txt + pages, counting requests."""
    hits: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hits.append(str(request.url))
        host, path = request.url.host, request.url.path
        if path == "/robots.txt":
            if host == "down.example":
                return httpx.Response(503)
            if host == "norobots.example":
                return httpx.Response(404)
            return httpx.Response(200, text="User-agent: *\nDisallow: /private\n")
        return httpx.Response(200, html=f"<html><title>{host}{path}</title><body>Obsah {path}</body></html>")

    webpolicy.reset()
    monkeypatch.setattr(webpolicy, "TRANSPORT", httpx.MockTransport(handler))
    monkeypatch.setattr(webpolicy, "MIN_INTERVAL", 0.2)
    # the private-address check resolves real DNS; these hosts are fake
    monkeypatch.setattr("app.tools.web._check_public", lambda url: None)
    yield hits
    webpolicy.reset()


def test_fetch_url_honours_robots_and_caches(fake_web):
    ctx = ctx_for("web-room")
    text = asyncio.run(FetchUrl().run({"url": "https://shop.example/produkt"}, ctx))
    assert "Obsah /produkt" in text
    with pytest.raises(ToolError, match="robots.txt"):
        asyncio.run(FetchUrl().run({"url": "https://shop.example/private/x"}, ctx))
    with pytest.raises(ToolError, match="does not answer"):
        asyncio.run(FetchUrl().run({"url": "https://down.example/"}, ctx))
    assert "Obsah /a" in asyncio.run(FetchUrl().run({"url": "https://norobots.example/a"}, ctx))

    before = len(fake_web)
    asyncio.run(FetchUrl().run({"url": "https://shop.example/produkt"}, ctx))  # cached
    assert len(fake_web) == before
    # robots.txt is read once per site
    assert sum(1 for h in fake_web if h == "https://shop.example/robots.txt") == 1


def test_one_site_is_not_hammered(fake_web):
    async def three():
        loop = asyncio.get_running_loop()
        start = loop.time()
        ctx = ctx_for("web-room")
        await asyncio.gather(*(FetchUrl().run({"url": f"https://shop.example/p{i}"}, ctx) for i in range(3)))
        return loop.time() - start

    assert asyncio.run(three()) >= 0.4  # 3 requests, 0.2 s apart


def test_web_search_uses_searxng(monkeypatch):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["params"] = dict(request.url.params)
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "Poptávka kuchyňská linka",
                        "url": "https://poptavky.example/1",
                        "content": "Plzeň",
                        "publishedDate": "2026-11-10T08:00:00",
                    },
                    {"title": "Druhý", "url": "https://b.example", "content": "x"},
                ]
            },
        )

    monkeypatch.setattr(webpolicy, "TRANSPORT", httpx.MockTransport(handler))
    monkeypatch.setattr(get_settings(), "searxng_url", "http://searxng:8080")
    out = asyncio.run(WebSearch().run({"query": "poptávka truhlář Plzeň", "time_range": "month"}, ctx_for("s")))
    assert "1. Poptávka kuchyňská linka (2026-11-10)\nhttps://poptavky.example/1" in out
    assert seen["params"] == {
        "q": "poptávka truhlář Plzeň",
        "format": "json",
        "language": "cs-CZ",
        "time_range": "month",
    }


def test_company_profile(client):
    from app.db import SessionLocal
    from app.models import Room
    from app.tools.company import CompanyProfile, CompanyProfileUpdate
    from app.variables import room_variables

    info = client.get("/api/company-profile").json()
    assert {s["id"] for s in info["schema"]} >= {"firma", "cenik", "zdroje"} and "není vyplněný" in info["summary"]
    body = {
        "firma": {"nazev": "Truhlářství Dřevo Plzeň", "ico": "12345678"},
        "oblast": {"mesto": "Plzeň", "dojezd_h": "2"},
        "obor": {"obor": "truhlářství", "nace": "31090, 16230"},
        "cenik": {"polozky": [{"kod": "KL", "nazev": "Kuchyňská linka", "jednotka": "m", "cena": "18 500"}, {}]},
    }
    r = client.put("/api/company-profile", json={"profile": body})
    assert r.status_code == 200, r.text
    p = r.json()["profile"]
    assert p["oblast"]["dojezd_h"] == 2 and p["obor"]["nace"] == ["31090", "16230"]
    assert p["cenik"]["polozky"] == [{"kod": "KL", "nazev": "Kuchyňská linka", "jednotka": "m", "cena": 18500}]
    assert client.put("/api/company-profile", json={"profile": {"firma": {"heslo": "x"}}}).status_code == 400

    room = make_room(client, name="Profil pokoj")
    ctx = ctx_for(room["id"])
    assert "Kuchyňská linka" in asyncio.run(CompanyProfile().run({"section": "cenik"}, ctx))
    assert CompanyProfileUpdate.requires_approval_default
    out = asyncio.run(CompanyProfileUpdate().run({"changes": {"komunikace": {"ton": "věcný, vykat"}}}, ctx))
    assert "tón: věcný" in out
    assert client.get("/api/company-profile").json()["profile"]["firma"]["nazev"] == "Truhlářství Dřevo Plzeň"
    with SessionLocal() as db:
        firma = room_variables(db, db.get(Room, room["id"]))["firma"]
    assert firma.startswith("Truhlářství Dřevo Plzeň (IČO 12345678); truhlářství; sídlo/provozovna Plzeň, dojezd 2 h")


def test_approval_queue(client):
    from app.connectors import email
    from app.tools.proposals import EmailUnsubscribe, ProposalsFind, Propose

    email.OUTBOX = []
    try:
        r = client.post(
            "/api/connectors",
            json={
                "name": "firemni_mail",
                "kind": "email",
                "config": {"host": "smtp.example.com", "security": "ssl", "username": "info@drevo-plzen.example"},
                "secret": {"password": "x"},
            },
        )
        assert r.status_code == 201, r.text
        top = make_room(client, name="Obchod Q")
        outreach = make_room(client, name="Outreach Q", parent_room_id=top["id"])
        ctx = ctx_for(outreach["id"])
        asyncio.run(
            RecordsSave().run({"table": "leady", "items": [{"key": "Kavárna Q | Plzeň", "status": "zelená"}]}, ctx)
        )
        mail = {"to": "majitel@kavarna-q.example", "subject": "Nábytek do kavárny", "body": "Dobrý den, …"}
        out = asyncio.run(
            Propose().run(
                {
                    "items": [
                        {
                            "kind": "email",
                            "title": "Kavárna Q",
                            "payload": mail,
                            "sources": [{"title": "Poptávka", "url": "https://poptavky.example/1"}],
                            "record": {"table": "leady", "key": "Kavárna Q | Plzeň"},
                        },
                        {"kind": "email", "title": "Bez adresy", "payload": {"subject": "x", "body": "y"}},
                        {"kind": "post", "title": "Příspěvek", "payload": {"text": "Nová kuchyň v Plzni"}},
                    ]
                },
                ctx,
            )
        )
        assert out.count("\nqueued ") + out.startswith("queued ") == 2 and "NOT queued 'Bez adresy'" in out
        assert email.OUTBOX == []  # nothing left yet

        q = client.get("/api/proposals").json()
        mine = {i["title"]: i for i in q["items"] if i["room_id"] == outreach["id"]}
        assert set(mine) == {"Kavárna Q", "Příspěvek"} and q["daily_limit"] == 30
        edited = {**mine["Kavárna Q"]["payload"], "body": "Dobrý den, upraveno."}
        r = client.post(f"/api/proposals/{mine['Kavárna Q']['id']}/decide", json={"approved": True, "payload": edited})
        assert r.status_code == 200 and r.json()["status"] == "sent", r.text
        msg = email.OUTBOX[0]["message"]
        assert msg["To"] == "majitel@kavarna-q.example" and "odhlasit" in msg["List-Unsubscribe"]
        assert "upraveno" in msg.get_content() and "odhlásit" in msg.get_content()
        # the lead moved on, the edit became feedback
        lead = client.get(f"/api/rooms/{top['id']}/records/leady").json()["items"][0]
        assert lead["status"] == "osloveno"
        fb = client.get(f"/api/rooms/{top['id']}/records/zpetna_vazba").json()["items"]
        assert fb[0]["data"]["po_uprave"]["body"] == "Dobrý den, upraveno."

        r = client.post(
            f"/api/proposals/{mine['Příspěvek']['id']}/decide", json={"approved": False, "note": "Bez fotky ne."}
        )
        assert r.json()["status"] == "rejected"
        found = asyncio.run(ProposalsFind().run({"status": ["rejected"]}, ctx_for(top["id"])))
        assert "Příspěvek" in found and "Bez fotky ne." in found
        assert (
            client.post(f"/api/proposals/{mine['Příspěvek']['id']}/decide", json={"approved": True}).status_code == 400
        )

        # opt-out: forever, also for new proposals
        asyncio.run(EmailUnsubscribe().run({"address": "Majitel@Kavarna-Q.example", "reason": "odpověď"}, ctx))
        again = asyncio.run(Propose().run({"items": [{"kind": "email", "title": "Znovu", "payload": mail}]}, ctx))
        assert "asked not to be contacted" in again

        # daily limit is checked by code
        from app.db import SessionLocal
        from app.settings_store import set_setting

        with SessionLocal() as db:
            set_setting(db, "outreach_daily_limit", 1)
        other = {**mail, "to": "info@developer-q.example"}
        asyncio.run(Propose().run({"items": [{"kind": "email", "title": "Developer Q", "payload": other}]}, ctx))
        pid = next(i["id"] for i in client.get("/api/proposals").json()["items"] if i["title"] == "Developer Q")
        r = client.post(f"/api/proposals/{pid}/decide", json={"approved": True})
        assert r.json()["status"] == "failed" and "limit" in r.json()["result"] and len(email.OUTBOX) == 1
        with SessionLocal() as db:
            set_setting(db, "outreach_daily_limit", 30)
        assert client.post(f"/api/proposals/{pid}/decide", json={"approved": True}).json()["status"] == "sent"
    finally:
        email.OUTBOX = None


def test_inbox_reads_each_message_once(client):
    from email.message import EmailMessage

    from app.connectors import inbox
    from app.connectors.tools import EmailInboxTool
    from app.db import SessionLocal
    from app.models import Connector

    r = client.post(
        "/api/connectors",
        json={
            "name": "faktury_mail",
            "kind": "email",
            "config": {
                "host": "smtp.example.com",
                "username": "faktury@drevo-plzen.example",
                "imap_host": "imap.example.com",
            },
            "secret": {"password": "x"},
        },
    )
    assert r.status_code == 201, r.text
    assert r.json()["config"]["imap_folder"] == "INBOX"

    def message(subject, sender, attach=None, reply_to=None):
        m = EmailMessage()
        m["From"], m["To"], m["Subject"] = sender, "faktury@drevo-plzen.example", subject
        m["Message-ID"] = f"<{abs(hash(subject))}@example.com>"
        if reply_to:
            m["In-Reply-To"] = reply_to
        m.set_content("Dobrý den,\nv příloze faktura.")
        if attach:
            m.add_attachment(b"%PDF-1.4 demo", maintype="application", subtype="pdf", filename=attach)
        return m.as_bytes()

    inbox.INBOX = [
        message("Faktura 2026-118", "Pila Novák <ucetni@pila-novak.example>", attach="FV 2026-118.pdf"),
        message("Re: Nábytek do kavárny", "majitel@kavarna-q.example", reply_to="<abc@drevo-plzen.example>"),
    ]
    try:
        with SessionLocal() as db:
            tool = EmailInboxTool(db.query(Connector).filter_by(name="faktury_mail").one())
        room = make_room(client, name="Faktury pokoj")
        ctx = ctx_for(room["id"])
        peek = asyncio.run(tool.run({"peek": True}, ctx))
        assert "Faktura 2026-118" in peek
        first = asyncio.run(tool.run({}, ctx))
        assert '"from": "ucetni@pila-novak.example"' in first and '"in_reply_to": "<abc@drevo-plzen.example>"' in first
        assert "mail/1/FV_2026-118.pdf" in first
        assert (ctx.workspace / "mail" / "1" / "FV_2026-118.pdf").read_bytes().startswith(b"%PDF")
        assert asyncio.run(tool.run({}, ctx)) == "No new messages."
        inbox.INBOX.append(message("Poptávka linka", "jana@example.example"))
        assert "Poptávka linka" in asyncio.run(tool.run({}, ctx))
    finally:
        inbox.INBOX = None


def test_validate_data_checks_by_code():
    from app.business_data import ico_valid, validate
    from app.tools.extraction import ValidateData

    assert ico_valid("00006947") and ico_valid("27082440") and not ico_valid("12345678")
    invoice = {
        "dodavatel": {"nazev": "Pila Novák s.r.o.", "ico": "27082440", "dic": "CZ27082440"},
        "cislo": "FV2026118",
        "vystaveno": "2026-11-02",
        "splatnost": "2026-11-16",
        "radky_dph": [{"sazba": 21, "zaklad": 10000, "dph": 2100}, {"sazba": 12, "zaklad": 1000, "dph": 120}],
        "celkem": 13220,
    }
    assert validate("invoice", invoice) == []
    bad = {**invoice, "celkem": 13000, "radky_dph": [{"sazba": 21, "zaklad": 10000, "dph": 2000}]}
    problems = validate("invoice", bad)
    assert any("should be 2100" in p for p in problems) and any("but the total is 13000" in p for p in problems)
    lead = {
        "key": "Kavárna U Mostu | Plzeň",
        "kdo": "Kavárna U Mostu",
        "co": "bar a police",
        "kde": "Plzeň",
        "datum": "2026-11-10",
        "zdroje": [],
        "kontakt": {"email": "info@umostu.example"},
        "skore": 80,
    }
    out = asyncio.run(ValidateData().run({"schema": "lead", "data": lead}, ctx_for("v")))
    assert out.startswith("FIX") and "zdroje" in out
    lead["zdroje"] = [{"url": "https://poptavky.example/1"}]
    out = asyncio.run(ValidateData().run({"schema": "lead", "data": [lead]}, ctx_for("v")))
    assert "kontakt.zdroj" in out and "'proc'" in out
    lead["kontakt"]["zdroj"] = "https://umostu.cz/kontakt"
    lead["proc"] = "Otevírají v lednu, poptávají bar na míru."
    assert asyncio.run(ValidateData().run({"schema": "lead", "data": lead}, ctx_for("v"))).startswith("ALL OK")


def test_read_document_text_and_eml(tmp_path):
    from email.message import EmailMessage

    from app.tools.extraction import ReadDocument

    ctx = ctx_for("docs-room")
    (ctx.workspace / "poptavka.txt").write_text("Kuchyňská linka 3,2 m, dub, do března.")
    assert "dub" in asyncio.run(ReadDocument().run({"path": "poptavka.txt"}, ctx))
    m = EmailMessage()
    m["From"], m["Subject"] = "jana@example.example", "Poptávka"
    m.set_content("Chci vestavěnou skříň 2,4 m.")
    (ctx.workspace / "dotaz.eml").write_bytes(m.as_bytes())
    out = asyncio.run(ReadDocument().run({"path": "dotaz.eml"}, ctx))
    assert "Subject: Poptávka" in out and "vestavěnou skříň" in out
    with pytest.raises(ToolError):
        asyncio.run(ReadDocument().run({"path": "../etc/passwd"}, ctx))


def test_gateway_calls_carry_client_and_room(monkeypatch):
    from types import SimpleNamespace

    from app.providers.base import CALL_TAGS, ChatMessage, ChatRequest, ProviderError, StreamCallbacks, call_tags
    from app.providers.openai_provider import OpenAICompatibleProvider

    seen = {}

    async def create(**kwargs):
        seen.update(kwargs)
        raise RuntimeError("stop here")

    provider = OpenAICompatibleProvider()
    fake = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(provider, "_client", lambda key, url: fake)
    req = ChatRequest(
        model="free",
        system="",
        messages=[ChatMessage(role="user", text="hi")],
        tools=[],
        params={},
        api_key="k",
        base_url="http://litellm:4000/v1",
    )

    async def call():
        CALL_TAGS.set(call_tags("demo-truhlar", "Prověrka partnerů"))
        try:
            await provider.chat(req, StreamCallbacks())
        except (RuntimeError, ProviderError):
            pass

    asyncio.run(call())
    assert seen["user"] == "demo-truhlar/Prověrka partnerů"
    assert seen["extra_body"] == {"metadata": {"tags": ["client:demo-truhlar", "room:Prověrka partnerů"]}}


def test_quote_is_calculated_by_code():
    from app.quote import QuoteError, calculate

    profile = {
        "obor": {"min_zakazka_kc": 5000},
        "cenik": {
            "polozky": [
                {"kod": "KL", "nazev": "Kuchyňská linka", "jednotka": "m", "cena": 18500},
                {"kod": "MONT", "nazev": "Montáž", "jednotka": "h", "cena": 650},
            ],
            "prirazky": [{"nazev": "Expres", "procento": 20}],
            "doprava_kc_km": 18,
            "dph_pct": 21,
            "platnost_dni": 30,
        },
    }
    q = {
        "polozky": [{"kod": "kl", "mnozstvi": 3.2}, {"kod": "MONT", "mnozstvi": 6, "mnozstvi_max": 10}],
        "prirazky": ["expres"],
        "doprava_km": 25,
    }
    r = calculate(profile, q)
    # 3.2*18500 = 59200; + montáž 3900–6500 = 63100–65700; +20 % = 75720–78840; + doprava 450
    assert r["bez_dph"] == {"od": 76170.0, "do": 79290.0}
    assert r["s_dph"] == {"od": 92165.7, "do": 95940.9} and r["radky"][1]["celkem"] == "3900–6500"
    with pytest.raises(QuoteError, match="not in the price list"):
        calculate(profile, {"polozky": [{"kod": "XX", "mnozstvi": 1}], "doprava_km": 0})
    small = calculate(profile, {"polozky": [{"kod": "MONT", "mnozstvi": 2}], "doprava_km": 0})
    assert small["pod_minimem"] and small["bez_dph"] == 1300.0


def test_sales_package_template_creates_the_room_tree(client):
    from app.db import SessionLocal
    from app.models import Agent, EvalSet, Room, Schedule
    from app.plugins import TOOLS

    r = client.post("/api/templates/builtin-sales-package/rooms", json={"lang": "cs"})
    assert r.status_code == 201, r.text
    warnings = r.json()["warnings"]
    # only the e-mail connector may be missing (it is created per client)
    assert all("firemni_mail" in w for w in warnings), warnings
    top = r.json()["room"]
    with SessionLocal() as db:
        children = db.query(Room).filter(Room.parent_room_id == top["id"]).all()
        import re

        names = sorted(re.sub(r" \(\d+\)$", "", c.name) for c in children)
        assert names == ["Cold outreach", "Hledání zakázek", "Poptávka → nabídka", "Prověrka partnerů"]
        for room in children:
            agents = db.query(Agent).filter(Agent.room_id == room.id).all()
            for a in agents:
                for t in a.tools:
                    assert t["name"] in TOOLS, f"{room.name}/{a.name}: unknown tool {t['name']}"
                assert a.model in ("free", "gpt-6-luna")  # paid = OpenAI only
            if room.strategy == "workflow":
                assert room.config["workflow"]["nodes"], room.name
            assert db.query(EvalSet).filter(EvalSet.room_id == room.id).count() == 1
        check = next(c for c in children if c.name.startswith("Prověrka partnerů"))
        assert len(db.query(EvalSet).filter(EvalSet.room_id == check.id).one().cases) == 10
        leads = next(c for c in children if c.name.startswith("Hledání zakázek"))
        assert leads.strategy == "workflow" and len(db.query(Agent).filter(Agent.room_id == leads.id).all()) == 9
        assert db.query(Schedule).filter(Schedule.room_id == leads.id).count() == 1


def test_travel_estimates_from_the_map():
    from app import geo_cz

    plzen = geo_cz.find("Plzeň")
    assert plzen["kod"] == 554791
    area = geo_cz.area("Plzeň", 2)
    districts = {d["okres"] for d in area["okresy"]}
    assert {"Rokycany", "Klatovy", "Praha"} <= districts and "Brno-město" not in districts
    assert 1.0 < geo_cz.estimate(plzen, geo_cz.find("Praha"))["hodin"] < 1.7
    with pytest.raises(geo_cz.GeoError):
        geo_cz.find("Neexistující Ves")


def test_mcp_room_template(client):
    from app.db import SessionLocal
    from app.models import Agent, Room, Skill
    from app.plugins import TOOLS

    r = client.post("/api/templates/builtin-mcp-server/rooms", json={"lang": "cs"})
    assert r.status_code == 201, r.text
    assert r.json()["warnings"] == []
    with SessionLocal() as db:
        room = db.get(Room, r.json()["room"]["id"])
        types = [n["type"] for n in room.config["workflow"]["nodes"]]
        assert "approval" in types
        skill = db.query(Skill).filter(Skill.name == "mcp-server-builder").one()
        for a in db.query(Agent).filter(Agent.room_id == room.id):
            assert skill.id in a.skills
            assert all(t["name"] in TOOLS for t in a.tools), a.name


def test_draft_only_email_is_never_sent(client):
    from app.connectors import email
    from app.tools.proposals import Propose

    email.OUTBOX = []
    try:
        room = make_room(client, name="Draft room")
        ctx = ctx_for(room["id"])
        asyncio.run(RecordsSave().run({"table": "leady", "items": [{"key": "Sklad X | Ostrava"}]}, ctx))
        item = {
            "kind": "email",
            "title": "Sklad X",
            "record": {"table": "leady", "key": "Sklad X | Ostrava"},
            "payload": {
                "to": "info@sklad-x.example",
                "subject": "Kategorizace prací",
                "body": "Dobrý den…",
                "draft_only": True,
            },
        }
        asyncio.run(Propose().run({"items": [item]}, ctx))
        pid = next(i["id"] for i in client.get("/api/proposals").json()["items"] if i["title"] == "Sklad X")
        r = client.post(f"/api/proposals/{pid}/decide", json={"approved": True}).json()
        assert r["status"] == "approved" and "nic nebylo odesláno" in r["result"] and email.OUTBOX == []
        lead = client.get(f"/api/rooms/{room['id']}/records/leady").json()["items"][0]
        assert lead["status"] == "připraveno k odeslání"
    finally:
        email.OUTBOX = None
