"""Shared data shapes of the business rooms and the checks code does on them (not the model).

Agents extract or produce data as JSON and call `validate_data` (tools/extraction.py) with one of these schema
names; the tool answers with a list of problems or "OK" plus normalised data. A model may write the JSON, but
whether the numbers add up, an IČO exists formally, a lead has a source … is decided here.

Schemas:
  lead      – one business opportunity, the object passed through the sales package (rooms 1 → 6 → 2 → 3)
  inquiry   – parameters of an enquiry (room 3)
  invoice   – a received invoice (room 7)
  quote     – a priced offer (room 3)
  tender    – a public tender summary (room 4)
"""

import re
from datetime import date
from typing import Any

import jsonschema

URL = {"type": "string", "pattern": r"^https?://\S+$"}
DATE = {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}"}
MONEY = {"type": ["number", "null"]}
SOURCES = {
    "type": "array",
    "minItems": 1,
    "items": {
        "type": "object",
        "properties": {"title": {"type": "string"}, "url": URL},
        "required": ["url"],
    },
}

SCHEMAS: dict[str, dict[str, Any]] = {
    "lead": {
        "type": "object",
        "required": ["key", "kdo", "co", "kde", "zdroje", "datum"],
        "properties": {
            "key": {"type": "string", "description": "'<firma nebo poptávající> | <obec>' – identifies the lead"},
            "kdo": {"type": "string"},
            "typ": {"type": "string", "enum": ["firma", "osoba", "verejny_zadavatel"]},
            "ico": {"type": ["string", "null"]},
            "co": {"type": "string", "description": "what they need"},
            "kde": {"type": "string", "description": "municipality"},
            "vzdalenost_h": {"type": ["number", "null"]},
            "kontakt": {
                "type": ["object", "null"],
                "properties": {
                    "email": {"type": ["string", "null"]},
                    "telefon": {"type": ["string", "null"]},
                    "jmeno": {"type": ["string", "null"]},
                    "zdroj": URL,
                },
            },
            "zdroje": SOURCES,
            "datum": DATE,
            "odhad_hodnoty_kc": MONEY,
            "skore": {"type": ["integer", "null"], "minimum": 0, "maximum": 100},
            "proc": {"type": ["string", "null"]},
        },
    },
    "inquiry": {
        "type": "object",
        "required": ["co", "polozky", "chybi"],
        "properties": {
            "co": {"type": "string"},
            "polozky": {
                "type": "array",
                "items": {
                    "type": "object",
                    "required": ["popis"],
                    "properties": {
                        "popis": {"type": "string"},
                        "mnozstvi": {"type": ["number", "null"]},
                        "jednotka": {"type": ["string", "null"]},
                        "rozmery": {"type": ["string", "null"]},
                        "material": {"type": ["string", "null"]},
                    },
                },
            },
            "termin": {"type": ["string", "null"]},
            "adresa": {"type": ["string", "null"]},
            "fotky": {"type": "array", "items": {"type": "string"}},
            "chybi": {"type": "array", "items": {"type": "string"}, "description": "concrete questions to ask"},
        },
    },
    "invoice": {
        "type": "object",
        "required": ["dodavatel", "cislo", "vystaveno", "splatnost", "radky_dph", "celkem"],
        "properties": {
            "dodavatel": {
                "type": "object",
                "required": ["nazev", "ico"],
                "properties": {
                    "nazev": {"type": "string"},
                    "ico": {"type": "string"},
                    "dic": {"type": ["string", "null"]},
                    "ucet": {"type": ["string", "null"]},
                },
            },
            "cislo": {"type": "string"},
            "vs": {"type": ["string", "null"]},
            "objednavka": {"type": ["string", "null"]},
            "vystaveno": DATE,
            "duzp": {"type": ["string", "null"]},
            "splatnost": DATE,
            "mena": {"type": "string", "default": "CZK"},
            "radky_dph": {
                "type": "array",
                "minItems": 1,
                "items": {
                    "type": "object",
                    "required": ["sazba", "zaklad", "dph"],
                    "properties": {
                        "sazba": {"type": "number"},
                        "zaklad": {"type": "number"},
                        "dph": {"type": "number"},
                    },
                },
            },
            "celkem": {"type": "number"},
            "stranka": {"type": ["integer", "null"]},
        },
    },
    "quote": {
        "type": "object",
        "required": ["polozky", "doprava_km"],
        "properties": {
            "polozky": {
                "type": "array",
                "minItems": 1,
                "items": {
                    "type": "object",
                    "required": ["kod", "mnozstvi"],
                    "properties": {
                        "kod": {"type": "string", "description": "code from the price list"},
                        "mnozstvi": {"type": "number", "exclusiveMinimum": 0},
                        "mnozstvi_max": {"type": ["number", "null"], "description": "for a range when data is missing"},
                        "poznamka": {"type": ["string", "null"]},
                    },
                },
            },
            "prirazky": {"type": "array", "items": {"type": "string"}, "description": "names from the price list"},
            "doprava_km": {"type": "number", "minimum": 0},
        },
    },
    "tender": {
        "type": "object",
        "required": ["nazev", "zadavatel", "url", "lhuta_nabidek", "pozadavky"],
        "properties": {
            "nazev": {"type": "string"},
            "zadavatel": {"type": "string"},
            "url": URL,
            "hodnota_kc": MONEY,
            "lhuta_nabidek": DATE,
            "prohlidka": {"type": ["string", "null"]},
            "pozadavky": {
                "type": "array",
                "items": {
                    "type": "object",
                    "required": ["pozadavek", "splneno", "zdroj"],
                    "properties": {
                        "pozadavek": {"type": "string"},
                        "splneno": {"type": "string", "enum": ["ano", "ne", "nevim"]},
                        "proc": {"type": "string"},
                        "zdroj": {"type": "string", "description": "document + page, e.g. 'ZD.pdf s. 12'"},
                    },
                },
            },
        },
    },
}


def ico_valid(ico: str) -> bool:
    """Czech company id: 8 digits with a mod-11 check digit."""
    digits = re.sub(r"\D", "", str(ico or ""))
    if len(digits) != 8:
        return False
    total = sum(int(d) * w for d, w in zip(digits[:7], range(8, 1, -1), strict=True))
    check = (11 - total % 11) % 10
    return check == int(digits[7])


def _date(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _checks(schema: str, data: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    if schema == "lead":
        if data.get("ico") and not ico_valid(data["ico"]):
            problems.append(f"IČO {data['ico']} is not a valid Czech IČO – leave it empty unless a source states it")
        contact = data.get("kontakt") or {}
        if (contact.get("email") or contact.get("telefon")) and not contact.get("zdroj"):
            problems.append("A contact needs kontakt.zdroj: the page where it is published (never guess e-mails)")
        if data.get("skore") is not None and not data.get("proc"):
            problems.append("A score needs 'proc': one sentence why")
        when = _date(data.get("datum"))
        if when and when > date.today():
            problems.append("datum is in the future")
    elif schema == "invoice":
        d = data.get("dodavatel") or {}
        if not ico_valid(d.get("ico", "")):
            problems.append(f"Supplier IČO {d.get('ico')} is not valid")
        if d.get("dic") and not re.fullmatch(r"CZ\d{8,10}", str(d["dic"]).replace(" ", "").upper()):
            problems.append(f"DIČ {d['dic']} does not look like CZ + 8–10 digits")
        base = vat = 0.0
        for row in data.get("radky_dph") or []:
            base += row["zaklad"]
            vat += row["dph"]
            expected = row["zaklad"] * row["sazba"] / 100
            if abs(expected - row["dph"]) > 1.0:
                problems.append(f"VAT {row['dph']} at {row['sazba']} % of {row['zaklad']} should be {expected:.2f}")
        if abs(base + vat - data["celkem"]) > 1.0:
            problems.append(f"Base {base:.2f} + VAT {vat:.2f} = {base + vat:.2f}, but the total is {data['celkem']}")
        issued, due = _date(data.get("vystaveno")), _date(data.get("splatnost"))
        if issued and due and due < issued:
            problems.append("splatnost is before vystaveno")
    elif schema == "tender":
        if _date(data.get("lhuta_nabidek")) is None:
            problems.append("lhuta_nabidek must be a date (YYYY-MM-DD)")
    return problems


def validate(schema: str, data: Any) -> list[str]:
    """Problems with the data; an empty list = OK."""
    if schema not in SCHEMAS:
        raise KeyError(f"Unknown schema '{schema}' – one of {', '.join(SCHEMAS)}")
    validator = jsonschema.Draft202012Validator(SCHEMAS[schema])
    problems = [
        f"{'/'.join(str(p) for p in e.absolute_path) or '(root)'}: {e.message}"
        for e in sorted(validator.iter_errors(data), key=lambda e: list(e.absolute_path))
    ]
    if problems:
        return problems
    return _checks(schema, data)
