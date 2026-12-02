"""Workplace measurement protocol: exceedances by code, numbers in the summary must match the table."""

import json

import pytest

from app import workplace

LIMITS = {
    "limity": [
        {
            "velicina": "hluk",
            "popis": "Hluk LAeq,8h",
            "jednotka": "dB(A)",
            "typ": "max",
            "limit": 85,
            "prepocet": "hluk_8h",
            "predpis": "NV 361/2007 Sb., § 11",
            "jistota": "ověřeno",
        },
        {
            "velicina": "prach",
            "popis": "Prach – celková koncentrace",
            "jednotka": "mg/m3",
            "typ": "max",
            "limit": 10,
            "prepocet": "prumer_8h",
            "predpis": "NV 361/2007 Sb., příl. 3",
            "jistota": "OVĚŘIT",
        },
        {
            "velicina": "osvetleni",
            "popis": "Osvětlenost",
            "jednotka": "lx",
            "typ": "min",
            "min": 300,
            "predpis": "ČSN EN 12464-1",
            "jistota": "OVĚŘIT",
        },
        {
            "velicina": "teplota",
            "popis": "Teplota",
            "jednotka": "°C",
            "typ": "range",
            "min": 18,
            "max": 28,
            "predpis": "NV 361/2007 Sb., příl. 1",
            "jistota": "OVĚŘIT",
        },
    ]
}
OK = """pracoviste,velicina,hodnota,jednotka,doba_expozice_h
Lisovna DEMO,hluk,83.5,dB(A),8
Brusírna DEMO,prach,6.2,mg/m3,8
Sklad DEMO,osvetleni,350,lx,8
Sklad DEMO,teplota,21,°C,8
"""
BAD = """pracoviste,velicina,hodnota,jednotka,doba_expozice_h
Lisovna DEMO,hluk,88.0,dB(A),8
Brusírna DEMO,prach,12.5,mg/m3,8
Sklad DEMO,osvetleni,350,lx,8
Lakovna DEMO,hluk,90,dB(A),2
"""


@pytest.fixture()
def limits(tmp_path):
    p = tmp_path / "limity.json"
    p.write_text(json.dumps(LIMITS, ensure_ascii=False))
    return workplace.load_limits(p)


def test_exceedances_by_code(limits):
    assert sum(r["prekroceno"] for r in workplace.evaluate(OK, limits)) == 0
    rows = workplace.evaluate(BAD, limits)
    assert [r["radek"] for r in rows if r["prekroceno"]] == [1, 2]
    # 90 dB for 2 h = 84 dB(A) over 8 h -> within the limit
    assert rows[3]["hodnota_porovnana"] == 84.0 and not rows[3]["prekroceno"]


def test_summary_numbers_must_match(limits, tmp_path):
    rows = workplace.evaluate(BAD, limits)
    good = "Zjištěna 2 překročení: hluk v lisovně 88 dB(A) (limit 85) a prach v brusírně 12,5 mg/m3 (limit 10)."
    assert workplace.check_summary(good, rows) == []
    assert workplace.check_summary("Hluk byl 91 dB(A).", rows) == ["91"]
    pdf = workplace.render(rows, good, "Návrh protokolu DEMO", tmp_path / "p.pdf")
    assert pdf.read_bytes().startswith(b"%PDF")
    with pytest.raises(workplace.ProtocolError):
        workplace.render(rows, "Překročeno o 7 dB.", "x", tmp_path / "q.pdf")
