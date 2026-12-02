"""Czech open-data tools: public tenders (ISVZ), hiring radar (MPSV vacancies), company leads (ARES).

They read the small extracts written by the `opendata` service (stacks/agent-studio/opendata/opendata.py) under
AGENT_STUDIO_OPENDATA_DIR – never the raw 185 MB files – and do all filtering, de-duplication and scoring in
code. No names of natural persons: tenders carry public bodies, vacancies only legal persons (the extract drops
contacts), leads only legal forms s.r.o. / a.s.
"""

import asyncio
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from .. import czech_registry as cr
from .. import geo_cz, records
from ..config import get_settings
from ..db import SessionLocal
from ..plugins import register_tool
from .base import Tool, ToolContext, ToolError, safe_path, truncate

# Occupational health: CPV 85147000 "Lékařské služby pro podniky" + words in the title / description.
PERSON_TITLE = re.compile(r"\b(MUDr|MDDr|Ing|Mgr|Bc|PhDr|JUDr|RNDr|doc|prof)\.", re.I)
OHS = re.compile(
    r"pracovn[ěe]\s?-?l[ée]ka[řr]|z[áa]vodn\w* l[ée]ka|l[ée]ka[řr]sk\w* prohl[íi]d"
    r"|(vstupn|preventivn|periodick)\w* (l[ée]ka[řr]sk\w* )?prohl[íi]dk\w* (zam[ěe]stnanc|pracovn)",
    re.I,
)
REGIONS = {  # RÚIAN region code -> name (MPSV uses these)
    "19": "Hlavní město Praha",
    "27": "Středočeský",
    "35": "Jihočeský",
    "43": "Plzeňský",
    "51": "Karlovarský",
    "60": "Ústecký",
    "78": "Liberecký",
    "86": "Královéhradecký",
    "94": "Pardubický",
    "108": "Vysočina",
    "116": "Jihomoravský",
    "124": "Olomoucký",
    "132": "Moravskoslezský",
    "141": "Zlínský",
}
# CZ-ISCO prefixes of jobs with typical health risks (category 2+ work): crafts, machine operators, drivers,
# labourers in construction / manufacturing / warehouses, warehouse clerks.
RISKY_ISCO = ("7", "8", "93", "4321", "9611", "9612")
NUTS_PRAHA_MSK = ("CZ010", "CZ080")


def _opendata() -> Path:
    return Path(get_settings().opendata_dir or "/opendata")


def _save_new(room_id: str, table: str, rows: list[dict[str, Any]]) -> list[str]:
    """Saves rows (key/status/data) to the room tree's table; returns keys that were new."""
    with SessionLocal() as db:
        owner = records.owner(db, room_id)
        out = records.save(db, owner, table, rows, "skip")
        db.commit()
    return [o["key"] for o in out if o["outcome"] == "new"]


@register_tool
class PublicTenders(Tool):
    name = "public_tenders"
    description = (
        "Public tenders from the official open data of the Registr veřejných zakázek (ISVZ, monthly extracts of the "
        "last 12 months). Default filter: occupational health services (CPV 85147000 and words like "
        "pracovnělékařské služby, závodní lékař, preventivní prohlídky zaměstnanců). Returns authority, title, "
        "estimated value, offer deadline, regions, evaluation criteria and a working link, sorted by deadline. "
        "With save_to_table it returns ONLY tenders not reported before (code de-duplication)."
    )
    label = {"cs": "Veřejné zakázky (open data ISVZ)", "en": "Public tenders (ISVZ open data)"}
    parameters = {
        "type": "object",
        "properties": {
            "keywords": {"type": "string", "description": "Optional regular expression instead of the default"},
            "cpv": {"type": "array", "items": {"type": "string"}, "description": "CPV prefixes, default 85147"},
            "nuts": {"type": "array", "items": {"type": "string"}, "description": "Region prefixes, e.g. CZ010"},
            "only_open": {"type": "boolean", "description": "Only tenders with a deadline in the future"},
            "save_to_table": {"type": "string", "description": "e.g. zakazky – report only new ones"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 50},
            "fallback": {"type": "string", "description": "Workspace JSON with a saved sample when data is missing"},
        },
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        files = sorted((_opendata() / "isvz").glob("VZ-*.json"))
        source = "ISVZ open data"
        items: list[dict[str, Any]] = []
        for f in files:
            items += json.loads(f.read_text(encoding="utf-8"))
        if not items and args.get("fallback"):
            path = safe_path(ctx.workspace, str(args["fallback"]))
            if path.is_file():
                items, source = json.loads(path.read_text(encoding="utf-8")), "ULOŽENÁ UKÁZKA (fallback)"
        if not items:
            raise ToolError("No tender data yet – the opendata service has not finished its first download")
        kw = re.compile(args["keywords"], re.I) if args.get("keywords") else OHS
        cpv = tuple(args.get("cpv") or ["85147"])
        nuts = tuple(args.get("nuts") or ())
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M")
        seen, out = set(), []
        for t in items:
            if t["id"] in seen or PERSON_TITLE.search(t["nazev"]):
                continue  # a tender named after a person (e.g. a contract with a doctor) is left out – no names
            if not (t["cpv"].startswith(cpv) or kw.search(f"{t['nazev']} {t['popis']}")):
                continue
            if nuts and not any(n.startswith(nuts) for n in t.get("nuts") or []):
                continue
            if args.get("only_open") and not (t.get("lhuta_nabidek") and t["lhuta_nabidek"] > now):
                continue
            seen.add(t["id"])
            out.append(t)
        # Open tenders first (nearest deadline first), then closed ones from the most recent, unknown last.
        out_open = sorted((t for t in out if (t.get("lhuta_nabidek") or "") > now), key=lambda t: t["lhuta_nabidek"])
        closed = sorted(
            (t for t in out if t.get("lhuta_nabidek") and t["lhuta_nabidek"] <= now),
            key=lambda t: t["lhuta_nabidek"],
            reverse=True,
        )
        out = out_open + closed + [t for t in out if not t.get("lhuta_nabidek")]
        if args.get("save_to_table"):
            rows = [
                {"key": t["id"], "status": "nahlášeno", "data": {k: t[k] for k in ("nazev", "odkaz", "lhuta_nabidek")}}
                for t in out
            ]
            new = set(await asyncio.to_thread(_save_new, ctx.room_id, str(args["save_to_table"]), rows))
            out = [t for t in out if t["id"] in new]
        limit = int(args.get("limit") or 15)
        return truncate(
            json.dumps({"zdroj": source, "pocet": len(out), "zakazky": out[:limit]}, ensure_ascii=False), 40000
        )


def _hiring(regions: list[str], isco: tuple[str, ...]) -> tuple[list[dict[str, Any]], str]:
    path = _opendata() / "mpsv" / "volna-mista-firmy.json"
    if not path.is_file():
        raise ToolError("No vacancy data yet – the opendata service has not finished its first download")
    doc = json.loads(path.read_text(encoding="utf-8"))
    firms: dict[str, dict[str, Any]] = {}
    for r in doc["radky"]:
        if regions and r["kraj"] not in regions:
            continue
        if not r["cz_isco"].startswith(isco):
            continue
        f = firms.setdefault(
            r["ico"], {"ico": r["ico"], "firma": r["firma"], "kraje": set(), "pozice": {}, "volna_mista": 0}
        )
        f["kraje"].add(REGIONS.get(r["kraj"], r["kraj"]))
        f["pozice"][r["profese"]] = f["pozice"].get(r["profese"], 0) + r["pocet_mist"]
        f["volna_mista"] += r["pocet_mist"]
    rows = sorted(firms.values(), key=lambda f: -f["volna_mista"])
    for f in rows:
        f["kraje"] = sorted(f["kraje"])
        f["pozice"] = [f"{k} ({v})" for k, v in sorted(f["pozice"].items(), key=lambda kv: -kv[1])[:5]]
        # Every new hire on such a position needs an entry medical check (vstupní prohlídka).
        f["odhad_vstupnich_prohlidek"] = f["volna_mista"]
        f["zdroj"] = f"https://ares.gov.cz/ekonomicke-subjekty?ico={f['ico']}"
    return rows, doc.get("stav_k", "")


@register_tool
class HiringRadar(Tool):
    name = "hiring_radar"
    description = (
        "Companies hiring many people for risky positions (warehouse, production, welders, drivers, construction) "
        "from the MPSV open data of vacancies, by region. Each firm: IČO, name, regions, top positions, number of "
        "vacancies and the estimate of entry medical checks (one per new hire). Legal persons only; no contact "
        "persons are ever included. Optionally saves them as leads (table, key 'firma | IČO')."
    )
    label = {"cs": "Radar náborové poptávky (MPSV)", "en": "Hiring radar (MPSV)"}
    parameters = {
        "type": "object",
        "properties": {
            "regions": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Region codes: 19 Praha, 132 Moravskoslezský (default both)",
            },
            "top": {"type": "integer", "minimum": 1, "maximum": 50},
            "icos": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Only these companies (IČO) – to check whether given leads are hiring; "
                "the answer lists which of them have no risky vacancies",
            },
            "save_to_table": {"type": "string"},
        },
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        regions = [str(r) for r in (args.get("regions") or ["19", "132"])]
        rows, stamp = await asyncio.to_thread(_hiring, regions, RISKY_ISCO)
        wanted = [str(i).strip().zfill(8) for i in args.get("icos") or []]
        if wanted:
            rows = [f for f in rows if f["ico"] in wanted]
        top = rows[: int(args.get("top") or 10)]
        if args.get("save_to_table"):
            leads = [
                {
                    "key": f"{f['firma']} | {f['ico']}",
                    "status": "nový",
                    "data": {
                        "kdo": f["firma"],
                        "ico": f["ico"],
                        "typ": "firma",
                        "kraje": f["kraje"],
                        "volna_mista": f["volna_mista"],
                        "pozice": f["pozice"],
                        "zdroje": [{"title": "MPSV – volná místa", "url": "https://data.mpsv.cz"}],
                        "zdroj_typ": "MPSV",
                    },
                }
                for f in top
            ]
            await asyncio.to_thread(_save_new, ctx.room_id, str(args["save_to_table"]), leads)
        out = {"stav_dat": stamp, "zdroj": "https://data.mpsv.cz/od/soubory/volna-mista/volna-mista.json", "firmy": top}
        if wanted:
            found = {f["ico"] for f in rows}
            out["bez_rizikovych_volnych_mist"] = [i for i in wanted if i not in found]
        return json.dumps(out, ensure_ascii=False)


# --- company leads (ARES) with a transparent score --------------------------------------------------------------

# Risky work by CZ-NACE 2025 prefix: points 0–40 (documented in the demo README).
NACE_RISK = [
    ("08", 40, "těžba"),
    ("24", 40, "hutnictví"),
    ("41", 40, "stavebnictví"),
    ("42", 40, "inženýrské stavby"),
    ("43", 35, "specializované stavební práce"),
    ("25", 35, "kovovýroba"),
    ("16", 35, "zpracování dřeva"),
    ("38", 35, "odpady"),
    ("52", 35, "skladování"),
    ("22", 30, "plasty a pryž"),
    ("28", 30, "strojírenství"),
    ("29", 30, "automotive"),
    ("10", 30, "potravinářská výroba"),
    ("49", 30, "pozemní doprava"),
    ("53", 25, "kurýrní služby"),
    ("33", 25, "opravy strojů"),
]
SIZE_POINTS = {"10–19": 10, "20–24": 12, "25–49": 15, "50–99": 20, "100–199": 25, "200–249": 25}
LEAD_NACE = [
    "52100",
    "52240",
    "49410",
    "53200",
    "41000",
    "42110",
    "43120",
    "43210",
    "43220",
    "25110",
    "25620",
    "22220",
    "16230",
    "10130",
    "10710",
    "29320",
    "28290",
    "24100",
    "38110",
    "33120",
]


def nace_points(codes: list[str]) -> tuple[int, str]:
    best = (0, "")
    for code in codes or []:
        for prefix, pts, label in NACE_RISK:
            if str(code).startswith(prefix) and pts > best[0]:
                best = (pts, label)
    return best


def lead_score(nace: list[str], size: str, in_region: bool, vacancies: int) -> tuple[int, str]:
    """skóre = obor (0–40) + velikost (0–30) + region (0/15) + růst (0–15) – see the README."""
    obor, label = nace_points(nace)
    big = size not in SIZE_POINTS and size not in ("bez zaměstnanců", "1–5", "6–9", "neuvedeno")
    vel = 30 if big else SIZE_POINTS.get(size, 0)
    reg = 15 if in_region else 0
    rust = min(15, vacancies)
    why = (
        f"{label or 'obor bez rizikových prací'} ({obor}), {size} zaměstnanců ({vel}), region ({reg}), "
        f"{vacancies} volných míst na rizikové pozice ({rust})"
    )
    return obor + vel + reg + rust, why


def _region_towns(region: str) -> list[str]:
    if region == "19":
        return ["Praha"]
    msk = {"Ostrava-město", "Karviná", "Frýdek-Místek", "Opava", "Nový Jičín", "Bruntál"}
    towns = [o for o in geo_cz._data() if o["okres"] in msk and o["obyvatel"] >= 9000]
    return [t["obec"] for t in sorted(towns, key=lambda t: -t["obyvatel"])][:14]


@register_tool
class CompanyLeads(Tool):
    name = "company_leads"
    description = (
        "Established companies (s.r.o., a.s.) in Praha and Moravskoslezský kraj in fields with risky work "
        "(production, warehouses, logistics, construction) from ARES, with employee size and a transparent score "
        "0–100 = field risk (0–40) + size (0–30) + region (15) + growth from MPSV vacancies (0–15). Saves them as "
        "leads (no names of people, only company, IČO, address and source) and returns the top N with a one-line "
        "reason. Takes a few minutes for many companies."
    )
    label = {"cs": "Leady: firmy s rizikovými pracemi (ARES)", "en": "Company leads (ARES)"}
    parameters = {
        "type": "object",
        "properties": {
            "regions": {"type": "array", "items": {"type": "string"}, "description": "19 Praha, 132 MSK"},
            "nace": {"type": "array", "items": {"type": "string"}},
            "top": {"type": "integer", "minimum": 1, "maximum": 50},
            "max_checked": {"type": "integer", "minimum": 10, "maximum": 300},
            "save_to_table": {"type": "string"},
            "csv_path": {"type": "string", "description": "e.g. leady/top20.csv"},
        },
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        regions = [str(r) for r in (args.get("regions") or ["19", "132"])]
        nace = [str(n) for n in (args.get("nace") or LEAD_NACE)]
        try:
            hiring, _ = await asyncio.to_thread(_hiring, regions, RISKY_ISCO)
        except ToolError:
            hiring = []
        vacancies = {h["ico"]: h["volna_mista"] for h in hiring}
        found: dict[str, dict[str, Any]] = {}
        for region in regions:
            for town in _region_towns(region):
                try:
                    code = geo_cz.find(town)["kod"]
                except geo_cz.GeoError:
                    continue
                for form in ("112", "121"):
                    for group in [nace] if region != "19" else [[n] for n in nace]:
                        got = await cr._search(
                            {
                                "czNace": group,
                                "sidlo": {"kodObce": code},
                                "pravniForma": [form],
                                "pocet": 200,
                                "start": 0,
                            }
                        )
                        if not got:
                            continue
                        for s in got[1]:
                            if s.get("datumZaniku"):
                                continue
                            found[s["ico"]] = {
                                "ico": s["ico"],
                                "firma": s.get("obchodniJmeno", ""),
                                "adresa": (s.get("sidlo") or {}).get("textovaAdresa", ""),
                                "obec": (s.get("sidlo") or {}).get("nazevObce", town),
                                "nace": s.get("czNace") or [],
                                "region": region,
                                "vznik": s.get("datumVzniku"),
                            }
        # Size lookups are one request each: check the most promising first (hiring, then oldest).
        order = sorted(found.values(), key=lambda f: (-vacancies.get(f["ico"], 0), f.get("vznik") or "9999"))
        leads = []
        for f in order[: int(args.get("max_checked") or 120)]:
            try:
                stat = await cr.res(f["ico"])
            except (httpx.HTTPError, ValueError):
                stat = None
            size = cr.employees_label((stat or {}).get("statistickeUdaje", {}).get("kategoriePoctuPracovniku"))
            score, why = lead_score(f["nace"], size, True, vacancies.get(f["ico"], 0))
            leads.append(
                {
                    **f,
                    "zamestnanci": size,
                    "skore": score,
                    "proc": why,
                    "zdroj": f"https://ares.gov.cz/ekonomicke-subjekty?ico={f['ico']}",
                }
            )
        leads.sort(key=lambda x: -x["skore"])
        top = leads[: int(args.get("top") or 20)]
        if args.get("save_to_table"):
            rows = [
                {
                    "key": f"{x['firma']} | {x['ico']}",
                    "status": "nový",
                    "data": {
                        "kdo": x["firma"],
                        "typ": "firma",
                        "ico": x["ico"],
                        "kde": x["obec"],
                        "adresa": x["adresa"],
                        "zamestnanci": x["zamestnanci"],
                        "skore": x["skore"],
                        "proc": x["proc"],
                        "zdroje": [{"title": "ARES", "url": x["zdroj"]}],
                        "zdroj_typ": "ARES",
                    },
                }
                for x in top
            ]
            await asyncio.to_thread(_save_new, ctx.room_id, str(args["save_to_table"]), rows)
        if args.get("csv_path"):
            import csv
            import io

            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow(["poradi", "skore", "firma", "ico", "obec", "zamestnanci", "zduvodneni", "zdroj"])
            for i, x in enumerate(top, 1):
                w.writerow([i, x["skore"], x["firma"], x["ico"], x["obec"], x["zamestnanci"], x["proc"], x["zdroj"]])
            path = safe_path(ctx.workspace, str(args["csv_path"]))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("﻿" + buf.getvalue(), encoding="utf-8")
        return truncate(
            json.dumps(
                {
                    "nalezeno_firem": len(found),
                    "prověřeno_velikost": len(leads),
                    "top": top,
                    "csv": args.get("csv_path"),
                },
                ensure_ascii=False,
            ),
            40000,
        )
