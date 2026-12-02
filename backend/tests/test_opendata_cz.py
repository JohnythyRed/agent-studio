"""Open-data tools: tenders, hiring radar and company leads – filtering, de-duplication and scoring by code."""

import asyncio
import json

import pytest

from app import czech_registry as cr
from app.config import get_settings
from app.tools import opendata_cz as od
from app.tools.base import ToolContext

from .conftest import make_room

TENDERS = [
    {
        "id": "RVZ1",
        "nazev": "Poskytování pracovnělékařských služeb",
        "popis": "",
        "cpv": "85147000",
        "nuts": ["CZ080"],
        "zadavatel": {"nazev": "Město Ostrava", "ico": "00845451"},
        "hodnota_czk": 900000.0,
        "lhuta_nabidek": "2099-01-15T10:00",
        "kriteria": ["Cena"],
        "odkaz": "https://vvz.nipez.cz/formulare-zakazky/Z1",
        "mesic": "10-2026",
    },
    {
        "id": "RVZ2",
        "nazev": "Závodní lékař pro DP",
        "popis": "",
        "cpv": "85120000",
        "nuts": ["CZ010"],
        "zadavatel": {"nazev": "DP Praha", "ico": "00005886"},
        "hodnota_czk": None,
        "lhuta_nabidek": "2020-01-01T10:00",
        "kriteria": [],
        "odkaz": "https://nen.nipez.cz/Zadavaci_postup/X",
        "mesic": "09-2026",
    },
    {
        "id": "RVZ3",
        "nazev": "Koordinátor BOZP na stavbě",
        "popis": "",
        "cpv": "71317200",
        "nuts": ["CZ080"],
        "zadavatel": {"nazev": "Kraj", "ico": "1"},
        "hodnota_czk": 1.0,
        "lhuta_nabidek": "2099-02-01T10:00",
        "kriteria": [],
        "odkaz": "x",
        "mesic": "10-2026",
    },
    {
        "id": "RVZ4",
        "nazev": "OS Opava – plnění smlouvy MUDr. Nováková",  # named after a person: never shown
        "popis": "pracovnělékařské služby",
        "cpv": "85147000",
        "nuts": ["CZ080"],
        "zadavatel": {"nazev": "Okresní soud", "ico": "2"},
        "hodnota_czk": None,
        "lhuta_nabidek": None,
        "kriteria": [],
        "odkaz": "y",
        "mesic": "10-2026",
    },
]
MPSV = {
    "stav_k": "x",
    "radky": [
        {
            "ico": "11111111",
            "firma": "Sklady Ostrava s.r.o.",
            "kraj": "132",
            "cz_isco": "9333",
            "profese": "Skladníci",
            "pocet_mist": 30,
            "inzeratu": 2,
        },
        {
            "ico": "11111111",
            "firma": "Sklady Ostrava s.r.o.",
            "kraj": "132",
            "cz_isco": "8322",
            "profese": "Řidiči",
            "pocet_mist": 5,
            "inzeratu": 1,
        },
        {
            "ico": "22222222",
            "firma": "Účetní Praha s.r.o.",
            "kraj": "19",
            "cz_isco": "2411",
            "profese": "Účetní",
            "pocet_mist": 50,
            "inzeratu": 1,
        },
        {
            "ico": "33333333",
            "firma": "Stavby Brno a.s.",
            "kraj": "116",
            "cz_isco": "7112",
            "profese": "Zedníci",
            "pocet_mist": 80,
            "inzeratu": 1,
        },
    ],
}


@pytest.fixture()
def opendata(tmp_path, monkeypatch):
    (tmp_path / "isvz").mkdir()
    (tmp_path / "isvz" / "VZ-10-2026.json").write_text(json.dumps(TENDERS, ensure_ascii=False))
    (tmp_path / "mpsv").mkdir()
    (tmp_path / "mpsv" / "volna-mista-firmy.json").write_text(json.dumps(MPSV, ensure_ascii=False))
    monkeypatch.setattr(get_settings(), "opendata_dir", str(tmp_path))
    return tmp_path


def ctx(room_id):
    ws = get_settings().workspaces_dir / room_id
    ws.mkdir(parents=True, exist_ok=True)
    return ToolContext(workspace=ws, run_id="r", agent_id="a", agent_name="A", room_id=room_id)


def test_tenders_filter_and_dedup(client, opendata):
    room = make_room(client, name="Zakázky OD")
    out = json.loads(asyncio.run(od.PublicTenders().run({}, ctx(room["id"]))))
    assert [t["id"] for t in out["zakazky"]] == ["RVZ1", "RVZ2"]  # open first; no BOZP coordinator
    out = json.loads(
        asyncio.run(od.PublicTenders().run({"only_open": True, "save_to_table": "zakazky"}, ctx(room["id"])))
    )
    assert [t["id"] for t in out["zakazky"]] == ["RVZ1"]
    again = json.loads(
        asyncio.run(od.PublicTenders().run({"only_open": True, "save_to_table": "zakazky"}, ctx(room["id"])))
    )
    assert again["pocet"] == 0  # already reported


def test_hiring_radar_no_people_and_regions(client, opendata):
    room = make_room(client, name="Radar OD")
    out = json.loads(asyncio.run(od.HiringRadar().run({"save_to_table": "leady"}, ctx(room["id"]))))
    firms = out["firmy"]
    assert [f["ico"] for f in firms] == ["11111111"]  # accountants are not risky, Brno is outside the regions
    assert firms[0]["volna_mista"] == 35 and firms[0]["odhad_vstupnich_prohlidek"] == 35
    rows = client.get(f"/api/rooms/{room['id']}/records/leady").json()["items"]
    assert rows[0]["data"]["ico"] == "11111111"


def test_hiring_radar_only_given_companies(client, opendata):
    room = make_room(client, name="Radar IČO")
    every = json.loads(asyncio.run(od.HiringRadar().run({}, ctx(room["id"]))))["firmy"]
    ico = every[0]["ico"]
    out = json.loads(asyncio.run(od.HiringRadar().run({"icos": [ico, "99999994"]}, ctx(room["id"]))))
    assert [f["ico"] for f in out["firmy"]] == [ico] and out["bez_rizikovych_volnych_mist"] == ["99999994"]


def test_lead_score_formula():
    score, why = od.lead_score(["52100"], "100–199", True, 8)
    assert score == 35 + 25 + 15 + 8 and "skladování" in why
    assert od.lead_score(["62010"], "1–5", True, 0)[0] == 15
    assert od.lead_score(["41000"], "500–999", True, 40)[0] == 100


def test_company_leads(client, opendata, monkeypatch):
    async def fake_search(body):
        return 2, [
            {
                "ico": "11111111",
                "obchodniJmeno": "Sklady Ostrava s.r.o.",
                "czNace": ["52100"],
                "sidlo": {"nazevObce": "Ostrava", "textovaAdresa": "Ostrava 1"},
                "datumVzniku": "2001-01-01",
            },
            {
                "ico": "44444444",
                "obchodniJmeno": "Malá kancelář s.r.o.",
                "czNace": ["62010"],
                "sidlo": {"nazevObce": "Ostrava", "textovaAdresa": "Ostrava 2"},
                "datumVzniku": "2010-01-01",
            },
        ]

    async def fake_res(ico):
        return {"statistickeUdaje": {"kategoriePoctuPracovniku": "310" if ico == "11111111" else "110"}}

    monkeypatch.setattr(cr, "_search", fake_search)
    monkeypatch.setattr(cr, "res", fake_res)
    room = make_room(client, name="Leady OD")
    out = json.loads(
        asyncio.run(
            od.CompanyLeads().run(
                {"regions": ["132"], "top": 2, "save_to_table": "leady", "csv_path": "leady/top.csv"}, ctx(room["id"])
            )
        )
    )
    assert out["top"][0]["ico"] == "11111111" and out["top"][0]["skore"] == 35 + 25 + 15 + 15
    csv = (ctx(room["id"]).workspace / "leady" / "top.csv").read_text(encoding="utf-8")
    assert "Sklady Ostrava" in csv and "skore" in csv
