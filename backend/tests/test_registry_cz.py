"""Partner check: the traffic light comes from fixed rules over (mocked) official registers."""

import asyncio
import json
from datetime import date

import httpx
import pytest

from app import czech_registry as cr
from app import webpolicy
from app.tools.base import ToolContext
from app.tools.registry_cz import CompanyCheck, VatPayerCheck

TODAY = date(2026, 11, 15)


def es(ico, name, founded="2015-03-01", dph=True, ir="NEEXISTUJICI", **extra):
    return {
        "ico": ico,
        "obchodniJmeno": name,
        "datumVzniku": founded,
        "czNace": ["31090"],
        "sidlo": {"textovaAdresa": "Plzeň"},
        "dic": f"CZ{ico}" if dph else None,
        "seznamRegistraci": {
            "stavZdrojeVr": "AKTIVNI",
            "stavZdrojeDph": "AKTIVNI" if dph else "NEEXISTUJICI",
            "stavZdrojeIr": ir,
        },
        **extra,
    }


VR = {
    "zaznamy": [
        {
            "primarniZaznam": True,
            "stavSubjektu": "AKTIVNI",
            "statutarniOrgany": [
                {
                    "clenoveOrganu": [
                        {
                            "nazevAngazma": "Jednatel",
                            "fyzickaOsoba": {"jmeno": "PETR", "prijmeni": "DVOŘÁK", "datumNarozeni": "1975-04-02"},
                        },
                        {
                            "nazevAngazma": "Jednatel",
                            "datumVymazu": "2020-01-01",
                            "fyzickaOsoba": {"jmeno": "OLD", "prijmeni": "FORMER", "datumNarozeni": "1960-01-01"},
                        },
                    ]
                }
            ],
        }
    ]
}


def adis(dic, unreliable="NE"):
    return (
        '<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/"><soapenv:Body>'
        '<StatusNespolehlivyPlatceResponse xmlns="http://adis.mfcr.cz/rozhraniCRPDPH/"><status statusCode="0"/>'
        f'<statusPlatceDPH dic="{dic}" nespolehlivyPlatce="{unreliable}" cisloFu="451"><zverejneneUcty><ucet>'
        '<standardniUcet predcisli="19" cislo="123456789" kodBanky="0100"/></ucet><ucet>'
        '<nestandardniUcet cislo="CZ6508000000192000145399"/></ucet></zverejneneUcty></statusPlatceDPH>'
        "</StatusNespolehlivyPlatceResponse></soapenv:Body></soapenv:Envelope>"
    )


def isir_xml(cases):
    data = "".join(
        f"<data><ic>{c.get('ic', '')}</ic><cisloSenatu>1</cisloSenatu><druhVec>INS</druhVec><bcVec>{c['n']}</bcVec>"
        f"<rocnik>2025</rocnik><nazevOrganizace>KS Plzeň</nazevOrganizace>"
        f"<datumNarozeni>{c.get('born', '')}</datumNarozeni><druhStavKonkursu>{c['stav']}</druhStavKonkursu>"
        f"<urlDetailRizeni>https://isir.justice.cz/detail/{c['n']}</urlDetailRizeni>"
        + (f"<datumPmUkonceniUpadku>{c['end']}</datumPmUkonceniUpadku>" if c.get("end") else "")
        + "</data>"
        for c in cases
    )
    return (
        '<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"><soap:Body>'
        f'<ns2:getIsirWsCuzkDataResponse xmlns:ns2="http://isirws.cca.cz/types/">{data}<stav><kodChyby>OK</kodChyby>'
        "</stav></ns2:getIsirWsCuzkDataResponse></soap:Body></soap:Envelope>"
    )


COMPANIES = {
    "27082440": es("27082440", "Stavby Dvořák s.r.o."),
    "25596641": es("25596641", "Nespolehlivá s.r.o."),
    "06655432": es("06655432", "Nováček s.r.o.", founded="2026-08-01", dph=False),
    "45274649": es("45274649", "Dluhy a.s."),
    "28512618": es("28512618", "Konec s.r.o. v likvidaci"),
    "12345687": {
        **es("12345687", "Stará a.s.", founded=None, dph=False),
        "seznamRegistraci": {
            "stavZdrojeRos": "NEEXISTUJICI",
            "stavZdrojeVr": "NEEXISTUJICI",
            "stavZdrojeRes": "HISTORICKY",
            "stavZdrojeRzp": "AKTIVNI",
        },
    },
    "71234567": es("71234567", "Jan Novák", pravniForma="101"),
}


@pytest.fixture(autouse=True)
def registers(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        url, body = str(request.url), request.content.decode()
        if "ekonomicke-subjekty-res/" in url:
            return httpx.Response(404)
        if "ekonomicke-subjekty-vr/" in url:
            return httpx.Response(200, json=VR)
        if "ekonomicke-subjekty/" in url:
            ico = url.rsplit("/", 1)[1]
            return httpx.Response(200, json=COMPANIES[ico]) if ico in COMPANIES else httpx.Response(404)
        if "adisrws" in url:
            dic = body.split("<roz:dic>")[1].split("<")[0]
            return httpx.Response(200, text=adis(dic, "ANO" if dic == "25596641" else "NE"))
        if "isir" in url:
            if "<ic>45274649</ic>" in body:
                return httpx.Response(200, text=isir_xml([{"ic": "45274649", "n": 77, "stav": "KONKURS"}]))
            if "<nazevOsoby>DVOŘÁK</nazevOsoby>" in body and "06655432" not in body:
                # same name, another birth date -> must be ignored; plus a finished case of the director
                return httpx.Response(
                    200,
                    text=isir_xml(
                        [
                            {"n": 5, "stav": "KONKURS", "born": "1990-01-01Z"},
                            {"n": 6, "stav": "ODSKRTNUTA", "born": "1975-04-02Z", "end": "2019-01-01Z"},
                        ]
                    ),
                )
            return httpx.Response(200, text=isir_xml([]))
        return httpx.Response(500)

    monkeypatch.setattr(cr, "TRANSPORT", httpx.MockTransport(handler))
    monkeypatch.setattr(cr, "INTERVAL", 0)
    webpolicy.reset()


def check(ico):
    return asyncio.run(cr.check_company(ico, today=TODAY))


def test_traffic_light_rules():
    r = check("27082440")
    # the director's finished insolvency makes it orange; the namesake born in 1990 is ignored
    assert r["semafor"] == "oranžová" and r["duvody"] == ["Insolvence jednatele PETR DVOŘÁK 1 INS 6/2025 (ukončená)"]
    assert r["jednatele"] == ["PETR DVOŘÁK (Jednatel)"] and "1975" not in json.dumps(r)
    assert "https://isir.justice.cz/detail/6" in r["zdroje"] and r["zaverky"]["stav"].startswith("ověř ručně")
    assert r["dph"]["ucty"] == ["19-123456789/0100", "CZ6508000000192000145399"]

    assert check("25596641")["semafor"] == "červená" and "Nespolehlivý plátce DPH" in check("25596641")["duvody"]
    young = check("06655432")
    assert young["semafor"] == "oranžová" and "méně než 6 měsíců" in young["duvody"][0]
    debts = check("45274649")
    assert debts["semafor"] == "červená" and "Insolvence firmy 1 INS 77/2025 (probíhá)" in debts["duvody"]
    assert "Společnost je v likvidaci" in check("28512618")["duvody"]
    old = check("12345687")  # only a historical record left in ARES
    assert old["semafor"] == "červená" and "není aktivní" in old["duvody"][0]
    missing = check("12345679")
    assert missing["semafor"] == "červená" and "neexistuje" in missing["duvody"][0]
    with pytest.raises(cr.RegistryError):
        check("abc")


def test_tools(tmp_path):
    ctx = ToolContext(workspace=tmp_path, run_id="r", agent_id="a", agent_name="A", room_id="x")
    out = json.loads(asyncio.run(CompanyCheck().run({"ico": "25596641"}, ctx)))
    assert out["semafor"] == "červená"
    vat = json.loads(asyncio.run(VatPayerCheck().run({"dic": "CZ27082440", "account": "19-0123456789/0100"}, ctx)))
    assert vat["platce_dph"] and vat["ucet_zverejnen"] and not vat["nespolehlivy"]
    vat = json.loads(asyncio.run(VatPayerCheck().run({"dic": "CZ27082440", "account": "1111/0300"}, ctx)))
    assert vat["ucet_zverejnen"] is False


def test_new_companies_saved_as_leads_by_code(client, monkeypatch):
    from app.tools.registry_cz import AresNewCompanies

    from .conftest import make_room

    async def fake_new(nace, codes, since, legal_forms=cr.LEGAL_FORMS):
        return [
            {
                "ico": f"0000000{i}",
                "nazev": f"Firma {i} s.r.o.",
                "vznik": "2026-11-01",
                "obec": "Plzeň",
                "adresa": "",
                "nace": ["41000"],
                "zdroj": f"https://ares.gov.cz/ekonomicke-subjekty?ico=0000000{i}",
            }
            for i in range(150)
        ], []

    monkeypatch.setattr(cr, "new_companies", fake_new)
    room = make_room(client, name="Leady ARES")
    from app.config import get_settings

    ws = get_settings().workspaces_dir / room["id"]
    ws.mkdir(parents=True, exist_ok=True)
    ctx = ToolContext(workspace=ws, run_id="r", agent_id="a", agent_name="A", room_id=room["id"])
    args = {"nace": ["41000"], "towns": ["Plzeň"], "save_to_table": "leady", "why": "Nová stavební firma"}
    out = json.loads(asyncio.run(AresNewCompanies().run(args, ctx)))
    assert out["nalezeno"] == 150 and out["ulozeno_novych"] == 150 and "firmy" not in out
    again = json.loads(asyncio.run(AresNewCompanies().run(args, ctx)))
    assert again["ulozeno_novych"] == 0 and again["uz_bylo"] == 150
    rows = client.get(f"/api/rooms/{room['id']}/records/leady?limit=200").json()
    assert rows["total"] == 150 and rows["items"][0]["data"]["skore"] >= 40


def test_privacy_mode_legal_persons_only():
    r = asyncio.run(cr.check_company("27082440", today=TODAY, legal_only=True))
    text = json.dumps(r, ensure_ascii=False)
    assert "DVOŘÁK" not in text and "PETR" not in text and r["pocet_clenu_statutarniho_organu"] == 1
    assert r["semafor"] == "oranžová" and "jméno nezveřejněno" in r["duvody"][0]
    assert r["zdroje_udaju"]["nazev"].startswith("https://ares.gov.cz")
    with pytest.raises(cr.RegistryError, match="fyzické osobě"):
        asyncio.run(cr.check_company("71234567", today=TODAY, legal_only=True))
