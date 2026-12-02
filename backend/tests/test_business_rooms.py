"""Code tools of the standalone business rooms (prices, accounting export, tenders, calendar)."""

import asyncio
import json
from xml.etree import ElementTree as ET

import httpx
import pytest

from app import accounting_export, shop_prices, webpolicy
from app.config import get_settings
from app.tools.base import ToolContext, ToolError
from app.tools.business_more import AccountingExport, CalendarIcs, ProductPrice, RepriceSuggest, TenderFilter


def ctx_for(room_id: str) -> ToolContext:
    ws = get_settings().workspaces_dir / room_id
    ws.mkdir(parents=True, exist_ok=True)
    return ToolContext(workspace=ws, run_id="r", agent_id="a", agent_name="A", room_id=room_id)


INVOICE = {
    "dodavatel": {"nazev": "Pila Novák s.r.o.", "ico": "27082440", "dic": "CZ27082440", "ucet": "19-123456789/0100"},
    "cislo": "FV2026118",
    "vs": "2026118",
    "vystaveno": "2026-11-02",
    "duzp": "2026-11-02",
    "splatnost": "2026-11-16",
    "radky_dph": [{"sazba": 21, "zaklad": 10000, "dph": 2100}, {"sazba": 12, "zaklad": 1000, "dph": 120}],
    "celkem": 13220,
}


def test_shop_price_parsing_and_repricing(client):
    html = """<html><script type="application/ld+json">{"@context":"https://schema.org","@type":"Product",
      "name":"Vrtačka X","gtin13":"8590000000001","offers":{"@type":"Offer","price":"1 299,00","priceCurrency":"CZK",
      "availability":"https://schema.org/InStock"}}</script></html>"""
    p = shop_prices.parse(html)
    assert p["cena"] == 1299.0 and p["skladem"] and p["ean"] == "8590000000001"
    assert shop_prices.parse('<meta property="product:price:amount" content="499">')["cena"] == 499
    assert shop_prices.parse("<p>nic</p>")["cena"] is None
    # cost 1000, margin 20 % -> floor 1250
    s = shop_prices.suggest(1400, 1000, 20, [1300, 1350])
    assert s["akce"] == "zlevnit" and s["nova_cena"] == 1299
    s = shop_prices.suggest(1400, 1000, 20, [1200])
    assert s["nova_cena"] == 1250 and s["proc"].endswith("na hranici marže")
    assert shop_prices.suggest(1250, 1000, 20, [1100])["akce"] == "beze změny"
    assert shop_prices.suggest(1000, 700, 10, [1200])["akce"] == "zdražit"
    out = json.loads(
        asyncio.run(
            RepriceSuggest().run(
                {
                    "items": [
                        {"produkt": "X", "cena": 1400, "nakupni_cena": 1000, "min_marze_pct": 20, "konkurence": [1300]}
                    ]
                },
                ctx_for("shop"),
            )
        )
    )
    assert out[0]["nova_cena"] == 1299


def test_product_price_tool(client, monkeypatch):
    def handler(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /secret\n")
        return httpx.Response(200, html='<span itemprop="price" content="2490"></span>')

    webpolicy.reset()
    monkeypatch.setattr(webpolicy, "TRANSPORT", httpx.MockTransport(handler))
    monkeypatch.setattr(webpolicy, "MIN_INTERVAL", 0)
    monkeypatch.setattr("app.tools.business_more._check_public", lambda url: None)
    out = json.loads(
        asyncio.run(
            ProductPrice().run({"urls": ["https://shop.example/p/1", "https://shop.example/secret/2"]}, ctx_for("shop"))
        )
    )
    assert out[0]["cena"] == 2490 and "robots.txt" in out[1]["chyba"]
    webpolicy.reset()


def test_accounting_exports(client):
    xml = accounting_export.pohoda([INVOICE], "12345678", predkontace="3Np", stredisko="DILNA")
    root = ET.fromstring(xml)
    ns = {
        "inv": "http://www.stormware.cz/schema/version_2/invoice.xsd",
        "typ": "http://www.stormware.cz/schema/version_2/type.xsd",
    }
    assert root.find(".//inv:invoiceType", ns).text == "receivedInvoice"
    assert root.find(".//typ:priceHigh", ns).text == "10000.00" and root.find(".//typ:priceLowVAT", ns).text == "120.00"
    assert root.find(".//typ:accountNo", ns).text == "19-123456789" and root.find(".//typ:bankCode", ns).text == "0100"
    money = ET.fromstring(accounting_export.money_s3([INVOICE]))
    assert money.find(".//Zaklad22").text == "10000.00" and money.find(".//Celkem").text == "13220.00"

    ctx = ctx_for("ucetni")
    bad = {**INVOICE, "cislo": "BAD1", "celkem": 99}
    msg = asyncio.run(
        AccountingExport().run({"format": "pohoda", "invoices": [INVOICE, bad], "path": "exp/p.xml"}, ctx)
    )
    assert "Exported 1 invoice" in msg and "BAD1" in msg and (ctx.workspace / "exp/p.xml").is_file()
    with pytest.raises(ToolError):
        asyncio.run(AccountingExport().run({"format": "money", "invoices": [bad]}, ctx))


def test_tender_filter_and_calendar(client):
    ctx = ctx_for("zakazky")
    tenders = [
        {
            "nazev": "Nábytek do školy",
            "cpv": ["39160000"],
            "misto": "Plzeňský kraj",
            "hodnota_kc": 800000,
            "lhuta": "2099-01-10",
        },
        {"nazev": "Silnice", "cpv": ["45233120"], "misto": "Plzeňský kraj", "lhuta": "2099-01-10"},
        {"nazev": "Nábytek Brno", "cpv": ["39100000"], "misto": "Jihomoravský kraj", "lhuta": "2099-01-10"},
        {"nazev": "Staré", "cpv": ["39100000"], "misto": "Plzeňský kraj", "lhuta": "2020-01-01"},
    ]
    out = json.loads(
        asyncio.run(TenderFilter().run({"tenders": tenders, "cpv": ["39100000"], "regions": ["Plzeňský kraj"]}, ctx))
    )
    assert [t["nazev"] for t in out["vybrano"]] == ["Nábytek do školy"]
    assert {t["nazev"]: t["proc"] for t in out["vyrazeno"]}["Staré"] == "lhůta uplynula"
    msg = asyncio.run(
        CalendarIcs().run(
            {
                "path": "kal/z.ics",
                "events": [
                    {
                        "title": "Lhůta: nábytek, škola",
                        "date": "2099-01-10",
                        "time": "10:00",
                        "url": "https://nen.nipez.cz/x",
                    },
                    {"title": "bez data"},
                ],
            },
            ctx,
        )
    )
    ics = (ctx.workspace / "kal/z.ics").read_text()
    assert msg.startswith("1 event") and "DTSTART;TZID=Europe/Prague:20990110T100000" in ics
    assert "SUMMARY:Lhůta: nábytek\\, škola" in ics


def test_knowledge_access_by_role(client):
    from app.db import SessionLocal
    from app.models import KnowledgeBase, Room
    from app.tools.knowledge import KbList

    from .conftest import make_room, make_user, rule

    room = make_room(client, name="Znalostní asistent T")
    with SessionLocal() as db:
        open_kb = KnowledgeBase(name="Směrnice T", kind="documents")
        hr_kb = KnowledgeBase(name="Mzdy T", kind="documents")
        db.add_all([open_kb, hr_kb])
        db.flush()
        r = db.get(Room, room["id"])
        r.kb_ids = [open_kb.id, hr_kb.id]
        r.config = {**(r.config or {}), "kb_roles": {"Mzdy T": ["HR"]}}
        db.commit()
    sklad, _ = make_user(client, [rule("rooms", "use")])
    ctx = ToolContext(
        workspace=ctx_for(room["id"]).workspace,
        run_id="r",
        agent_id="a",
        agent_name="A",
        room_id=room["id"],
        user_id=sklad["id"],
    )
    out = asyncio.run(KbList().run({}, ctx))
    assert "Směrnice T" in out and "Mzdy T" not in out
    admin = client.get("/api/auth/me").json()
    ctx.user_id = admin.get("id") or admin.get("user", {}).get("id")
    out = asyncio.run(KbList().run({}, ctx))
    assert "Mzdy T" in out


@pytest.mark.parametrize(
    "tid",
    [
        "builtin-biz-content",
        "builtin-biz-reviews",
        "builtin-biz-knowledge",
        "builtin-biz-invoices",
        "builtin-biz-support",
        "builtin-biz-tenders",
        "builtin-biz-prices",
        "builtin-biz-grants",
    ],
)
def test_standalone_templates_create_rooms(client, tid):
    from app.db import SessionLocal
    from app.models import Agent, EvalSet, Room, Schedule
    from app.plugins import TOOLS

    r = client.post(f"/api/templates/{tid}/rooms", json={"lang": "cs"})
    assert r.status_code == 201, r.text
    assert all("faktury_mail" in w or "podpora_mail" in w for w in r.json()["warnings"]), r.json()["warnings"]
    with SessionLocal() as db:
        room = db.get(Room, r.json()["room"]["id"])
        for a in db.query(Agent).filter(Agent.room_id == room.id):
            assert all(t["name"] in TOOLS for t in a.tools), (a.name, [t["name"] for t in a.tools])
        es = db.query(EvalSet).filter(EvalSet.room_id == room.id).one()
        assert len(es.cases) >= 5 and es.judge.get("model") in ("free", "gpt-6-luna")
        if room.strategy == "workflow":
            assert room.config["workflow"]["nodes"]
        for s in db.query(Schedule).filter(Schedule.room_id == room.id):
            assert not s.enabled


def test_monthly_schedule():
    from datetime import UTC, datetime

    from app.scheduler import ScheduleError, next_run, validate_trigger

    tr = validate_trigger({"type": "monthly", "day": 1, "time": "08:00"}, "Europe/Prague")
    nxt = next_run(tr, "Europe/Prague", datetime(2026, 11, 15, 12, 0, tzinfo=UTC))
    assert nxt == datetime(2026, 12, 1, 7, 0, tzinfo=UTC)
    nxt = next_run(tr, "Europe/Prague", datetime(2026, 12, 20, 12, 0, tzinfo=UTC))
    assert nxt == datetime(2027, 1, 1, 7, 0, tzinfo=UTC)
    with pytest.raises(ScheduleError):
        validate_trigger({"type": "monthly", "day": 31, "time": "08:00"}, "Europe/Prague")
