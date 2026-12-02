"""Company profile: who the client is – trade, area, price list, tone, target customers – filled in once per building.

A building is one client (its own database, files and users), so the profile lives in the building's settings
(`app_settings["company_profile"]`). Every business room reads it instead of asking again:
- agents with the `company_profile` tool read a section (or all of it),
- `company_profile_update` (onboarding agent) proposes a change – it asks for approval by default,
- prompts and tasks may use {{firma}}, a one-paragraph summary (variables.py).

The form in the app (Nastavení → Profil firmy) is drawn from SCHEMA, so a new field needs only a line here.
Field types: text, longtext, number, list (of strings), table (rows with the given columns).
"""

from typing import Any

from sqlalchemy.orm import Session

from .settings_store import get_setting, set_setting

KEY = "company_profile"
MAX_ROWS = 500
MAX_TEXT = 20000

SCHEMA: list[dict[str, Any]] = [
    {
        "id": "firma",
        "label": "Firma",
        "fields": [
            {"id": "nazev", "label": "Název", "type": "text"},
            {"id": "ico", "label": "IČO", "type": "text"},
            {"id": "dic", "label": "DIČ", "type": "text"},
            {"id": "web", "label": "Web", "type": "text"},
            {"id": "email", "label": "E-mail", "type": "text"},
            {"id": "telefon", "label": "Telefon", "type": "text"},
            {"id": "adresa", "label": "Adresa provozovny", "type": "text"},
            {"id": "popis", "label": "Čím se firma zabývá (volným textem)", "type": "longtext"},
        ],
    },
    {
        "id": "obor",
        "label": "Obor a zákazníci",
        "fields": [
            {"id": "obor", "label": "Obor", "type": "text", "hint": "např. truhlářství – nábytek na míru"},
            {"id": "nace", "label": "CZ-NACE", "type": "list", "hint": "např. 31090, 16230"},
            {"id": "cpv", "label": "CPV kódy (veřejné zakázky)", "type": "list", "hint": "např. 39100000"},
            {"id": "sluzby", "label": "Služby a produkty", "type": "list"},
            {"id": "cilovy_zakaznik", "label": "Cílový zákazník", "type": "longtext"},
            {"id": "nechceme", "label": "Co nechceme (zakázky, zákazníci)", "type": "longtext"},
            {"id": "min_zakazka_kc", "label": "Nejmenší zakázka (Kč)", "type": "number"},
        ],
    },
    {
        "id": "oblast",
        "label": "Oblast působnosti",
        "fields": [
            {"id": "mesto", "label": "Odkud jezdíme (město)", "type": "text"},
            {"id": "dojezd_h", "label": "Dojezd (hodin autem)", "type": "number"},
            {"id": "regiony", "label": "Kraje / okresy", "type": "list", "hint": "Doplní geograf, můžeš upravit."},
        ],
    },
    {
        "id": "komunikace",
        "label": "Tón komunikace",
        "fields": [
            {"id": "ton", "label": "Tón", "type": "longtext", "hint": "např. věcný, přátelský, bez superlativů"},
            {"id": "osloveni", "label": "Oslovení", "type": "text", "hint": "vykání / tykání"},
            {"id": "podpis", "label": "Podpis e-mailu", "type": "longtext"},
            {"id": "vzory", "label": "Vzory textů, které se líbí", "type": "longtext"},
        ],
    },
    {
        "id": "cenik",
        "label": "Ceník",
        "fields": [
            {
                "id": "polozky",
                "label": "Položky",
                "type": "table",
                "columns": [
                    {"id": "kod", "label": "Kód"},
                    {"id": "nazev", "label": "Název"},
                    {"id": "jednotka", "label": "Jednotka", "hint": "m, m2, ks, h"},
                    {"id": "cena", "label": "Cena bez DPH (Kč)", "type": "number"},
                    {"id": "poznamka", "label": "Poznámka"},
                ],
            },
            {
                "id": "prirazky",
                "label": "Přirážky a slevy",
                "type": "table",
                "columns": [
                    {"id": "nazev", "label": "Název"},
                    {"id": "procento", "label": "%", "type": "number"},
                    {"id": "kdy", "label": "Kdy se použije"},
                ],
            },
            {"id": "doprava_kc_km", "label": "Doprava (Kč za km vzdálenosti, zpáteční cesta v ceně)", "type": "number"},
            {"id": "dph_pct", "label": "DPH (%)", "type": "number", "hint": "0 = neplátce"},
            {"id": "platnost_dni", "label": "Platnost nabídky (dní)", "type": "number"},
            {"id": "podminky", "label": "Obchodní podmínky do nabídky", "type": "longtext"},
            {"id": "pravidla", "label": "Pravidla kalkulace (volným textem)", "type": "longtext"},
        ],
    },
    {
        "id": "reference",
        "label": "Reference a kvalifikace",
        "fields": [
            {
                "id": "reference",
                "label": "Reference",
                "type": "table",
                "columns": [
                    {"id": "nazev", "label": "Zakázka"},
                    {"id": "popis", "label": "Popis"},
                    {"id": "rok", "label": "Rok"},
                    {"id": "hodnota_kc", "label": "Hodnota (Kč)", "type": "number"},
                    {"id": "url", "label": "Odkaz"},
                ],
            },
            {"id": "obrat_kc", "label": "Roční obrat (Kč)", "type": "number"},
            {"id": "zamestnanci", "label": "Počet zaměstnanců", "type": "number"},
            {"id": "certifikace", "label": "Certifikace a oprávnění", "type": "list"},
            {"id": "investice", "label": "Plánované investice (stroje, software, rekonstrukce)", "type": "list"},
        ],
    },
    {
        "id": "zdroje",
        "label": "Zdroje zakázek",
        "fields": [
            {
                "id": "zdroje",
                "label": "Ověřené zdroje",
                "type": "table",
                "hint": "Know-how pro obor: kde se hledají zákazníci. Podmínky webu ověř ručně.",
                "columns": [
                    {"id": "nazev", "label": "Název"},
                    {"id": "url", "label": "Adresa"},
                    {"id": "typ", "label": "Typ", "hint": "poptávky, inzeráty, zakázky, ARES, stavby, signály"},
                    {"id": "podminky", "label": "Smí se číst automaticky?", "hint": "ano / ne / jen ručně"},
                    {"id": "poznamka", "label": "Poznámka"},
                ],
            },
            {"id": "klicova_slova", "label": "Klíčová slova", "type": "list"},
        ],
    },
    {
        "id": "trh",
        "label": "Konkurence a e-shop",
        "fields": [
            {
                "id": "konkurenti",
                "label": "Konkurenti",
                "type": "table",
                "columns": [{"id": "nazev", "label": "Název"}, {"id": "url", "label": "Web"}],
            },
            {"id": "min_marze_pct", "label": "Minimální marže (%)", "type": "number"},
        ],
    },
    {
        "id": "zpetna_vazba",
        "label": "Co se agenti naučili",
        "fields": [
            {
                "id": "kriteria",
                "label": "Kritéria z tvé zpětné vazby",
                "type": "longtext",
                "hint": "Agenti sem navrhují úpravy podle leadů a návrhů, které schválíš nebo zamítneš.",
            },
        ],
    },
]

SECTIONS = {s["id"]: s for s in SCHEMA}


class ProfileError(ValueError):
    pass


def _clean_field(field: dict[str, Any], value: Any) -> Any:
    kind = field.get("type", "text")
    if value is None or value == "":
        return None
    if kind == "number":
        try:
            number = float(str(value).replace(" ", "").replace(",", "."))
        except ValueError as exc:
            raise ProfileError(f"{field['label']}: expected a number") from exc
        return int(number) if number.is_integer() else number
    if kind == "list":
        items = value if isinstance(value, list) else str(value).replace(";", ",").split(",")
        return [str(x).strip()[:500] for x in items if str(x).strip()][:MAX_ROWS]
    if kind == "table":
        if not isinstance(value, list):
            raise ProfileError(f"{field['label']}: expected a list of rows")
        rows = []
        for raw in value[:MAX_ROWS]:
            if not isinstance(raw, dict):
                continue
            row = {}
            for col in field["columns"]:
                cell = _clean_field({"label": col["label"], "type": col.get("type", "text")}, raw.get(col["id"]))
                if cell is not None:
                    row[col["id"]] = cell
            if row:
                rows.append(row)
        return rows
    return str(value).strip()[:MAX_TEXT]


def clean(data: Any, base: dict[str, Any] | None = None) -> dict[str, Any]:
    """Validated profile; sections and fields not in SCHEMA are dropped. `base` = merge into this profile."""
    if not isinstance(data, dict):
        raise ProfileError("The profile is an object of sections")
    out = {k: dict(v) for k, v in (base or {}).items() if k in SECTIONS and isinstance(v, dict)}
    for sid, values in data.items():
        section = SECTIONS.get(sid)
        if section is None:
            raise ProfileError(f"Unknown section '{sid}' – sections: {', '.join(SECTIONS)}")
        if not isinstance(values, dict):
            raise ProfileError(f"Section '{sid}' is an object of fields")
        fields = {f["id"]: f for f in section["fields"]}
        target = out.setdefault(sid, {})
        for fid, value in values.items():
            if fid not in fields:
                raise ProfileError(f"Unknown field '{sid}.{fid}' – fields: {', '.join(fields)}")
            cleaned = _clean_field(fields[fid], value)
            if cleaned is None or cleaned == []:
                target.pop(fid, None)
            else:
                target[fid] = cleaned
        if not target:
            out.pop(sid)
    return out


def get(db: Session) -> dict[str, Any]:
    value = get_setting(db, KEY)
    return value if isinstance(value, dict) else {}


def save(db: Session, data: dict[str, Any], merge: bool = False) -> dict[str, Any]:
    profile = clean(data, get(db) if merge else None)
    set_setting(db, KEY, profile)
    return profile


def summary(profile: dict[str, Any]) -> str:
    """One paragraph for {{firma}}: name, trade, place, area, tone."""
    f, o, a, k = (profile.get(s, {}) for s in ("firma", "obor", "oblast", "komunikace"))
    if not (f or o or a):
        return "(profil firmy zatím není vyplněný – Nastavení → Profil firmy)"
    parts = [f.get("nazev") or "Firma"]
    if f.get("ico"):
        parts[0] += f" (IČO {f['ico']})"
    if o.get("obor"):
        parts.append(o["obor"])
    if a.get("mesto"):
        parts.append(f"sídlo/provozovna {a['mesto']}" + (f", dojezd {a['dojezd_h']} h" if a.get("dojezd_h") else ""))
    if o.get("cilovy_zakaznik"):
        parts.append("zákazníci: " + o["cilovy_zakaznik"][:300])
    if k.get("ton"):
        parts.append("tón: " + k["ton"][:200])
    return "; ".join(parts) + ". Podrobnosti v nástroji company_profile."


def schema_text() -> str:
    """The sections and fields, for the agents' tool descriptions."""
    return "; ".join(f"{s['id']} ({', '.join(f['id'] for f in s['fields'])})" for s in SCHEMA)
