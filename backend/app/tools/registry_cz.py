"""Czech register tools (czech_registry.py): check a business partner, a VAT payer and its bank account."""

import asyncio
import json
import re
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from .. import czech_registry as cr
from .. import geo_cz
from ..plugins import register_tool
from .base import Tool, ToolContext, ToolError, truncate


def _account(value: str) -> str:
    """Comparable form: Czech '19-0123456789/0100' == '19-123456789/0100'; IBANs without spaces."""
    text = re.sub(r"\s", "", str(value)).upper()
    m = re.fullmatch(r"(?:(\d{1,6})-)?(\d{1,10})/(\d{4})", text)
    if not m:
        return text
    prefix, number, bank = m.groups()
    return f"{int(prefix or 0)}-{int(number)}/{bank}"


@register_tool
class CompanyCheck(Tool):
    name = "company_check"
    description = (
        "Check a Czech company by IČO in the official registers: ARES, the commercial register (directors), the "
        "VAT register (unreliable payer, bank accounts) and the insolvency register (company and directors). "
        "Returns the traffic light (zelená / oranžová / červená) decided by fixed rules, the reasons and the "
        "source links. Do not change the colour – only summarise the reasons in one sentence. Annual accounts "
        "are not checked automatically: the result links where a person can look."
    )
    label = {"cs": "Prověřit firmu (ARES, OR, DPH, ISIR)", "en": "Check a Czech company"}
    parameters = {
        "type": "object",
        "properties": {
            "ico": {"type": "string", "description": "IČO (8 digits)"},
            "legal_only": {"type": "boolean", "description": "Privacy mode: refuse OSVČ, no names of people"},
        },
        "required": ["ico"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        try:
            result = await cr.check_company(args.get("ico"), legal_only=bool(args.get("legal_only")))
        except cr.RegistryError as exc:
            raise ToolError(str(exc)) from exc
        return truncate(json.dumps(result, ensure_ascii=False, indent=1), 30000)


@register_tool
class VatPayerCheck(Tool):
    name = "vat_payer_check"
    description = (
        "Check a VAT payer (DIČ) in the Czech VAT register: unreliable payer yes/no and the published bank "
        "accounts. With 'account' it says whether that account is published (paying to an unpublished account "
        "of a VAT payer over 270 000 Kč can make you liable for their VAT)."
    )
    label = {"cs": "Plátce DPH a jeho účty", "en": "VAT payer and accounts"}
    parameters = {
        "type": "object",
        "properties": {"dic": {"type": "string"}, "account": {"type": "string", "description": "e.g. 123-456/0100"}},
        "required": ["dic"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        try:
            status = await cr.vat_status(str(args.get("dic") or ""))
        except httpx.HTTPError as exc:
            raise ToolError(f"The VAT register did not answer ({exc})") from exc
        if status is None:
            return json.dumps({"dic": args.get("dic"), "platce_dph": False}, ensure_ascii=False)
        out: dict[str, Any] = {"dic": args.get("dic"), "platce_dph": True, **status}
        if args.get("account"):
            out["ucet_zverejnen"] = any(_account(a) == _account(args["account"]) for a in status["ucty"])
        out["zdroj"] = "https://adisspr.mfcr.cz/dpr/DphReg"
        return json.dumps(out, ensure_ascii=False, indent=1)


def _save_leads(room_id: str, table: str, items: list[dict[str, Any]], why: str) -> dict[str, int]:
    """New companies -> lead rows, by code (no model tokens). Score: 40 for the target field + freshness."""
    from .. import records
    from ..db import SessionLocal

    today = datetime.now(UTC).date()
    rows = []
    for f in items:
        days = (today - datetime.fromisoformat(f["vznik"]).date()).days
        fresh = 30 if days <= 30 else 20 if days <= 90 else 10 if days <= 180 else 5
        reason = f"Nově založená firma ({days} dní), obor CZ-NACE {', '.join(f['nace'][:3])}"
        rows.append(
            {
                "key": f"{f['nazev']} | {f['obec']}",
                "status": "nový",
                "data": {
                    "kdo": f["nazev"],
                    "typ": "firma",
                    "ico": f["ico"],
                    "co": why or reason,
                    "kde": f["obec"],
                    "adresa": f.get("adresa", ""),
                    "zdroje": [{"title": "ARES", "url": f["zdroj"]}],
                    "datum": f["vznik"],
                    "skore": 40 + fresh,
                    "proc": reason,
                    "zdroj_typ": "ARES",
                },
            }
        )
    with SessionLocal() as db:
        owner = records.owner(db, room_id)
        result = []
        for i in range(0, len(rows), 100):
            result += records.save(db, owner, table, rows[i : i + 100], "skip")
        db.commit()
    new = sum(1 for r in result if r["outcome"] == "new")
    return {"ulozeno_novych": new, "uz_bylo": len(result) - new}


@register_tool
class AresNewCompanies(Tool):
    name = "ares_new_companies"
    description = (
        "Companies recently founded in given towns with given CZ-NACE 2025 codes, from ARES (official register) – a "
        "signal that they will need equipment, furniture, services … Give exact 5-digit CZ-NACE 2025 codes (e.g. "
        "56110 restaurants, 56300 bars and cafés, 55100 hotels, 71110 architects, 47190 shops, 41000 construction of "
        "buildings; old codes such as 56100 find nothing) and municipality names (max 20, biggest first). "
        "Every company comes with its ARES link as the source."
    )
    label = {"cs": "ARES: nové firmy v oboru", "en": "ARES: new companies"}
    parameters = {
        "type": "object",
        "properties": {
            "nace": {"type": "array", "items": {"type": "string"}, "description": "CZ-NACE codes"},
            "towns": {"type": "array", "items": {"type": "string"}, "description": "Municipality names (max 20)"},
            "since_days": {"type": "integer", "minimum": 1, "maximum": 730, "description": "Founded within (90)"},
            "save_to_table": {
                "type": "string",
                "description": "e.g. leady: save every company as a lead by code "
                "(status nový, score by freshness) and return only counts – use it for many companies",
            },
            "why": {"type": "string", "description": "Why such a company needs our service (goes to every lead)"},
        },
        "required": ["nace", "towns"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        codes, unknown = [], []
        for name in (args.get("towns") or [])[:20]:
            try:
                town = geo_cz.find(str(name))
                if town["kod"]:
                    codes.append(town["kod"])
            except geo_cz.GeoError:
                unknown.append(str(name))
        nace = [re.sub(r"\D", "", str(n)) for n in args.get("nace") or [] if re.sub(r"\D", "", str(n))]
        if not codes or not nace:
            raise ToolError("Give at least one known municipality and one CZ-NACE code")
        since = datetime.now(UTC).date() - timedelta(days=int(args.get("since_days") or 90))
        try:
            items, notes = await cr.new_companies(nace, codes, since)
        except (cr.RegistryError, httpx.HTTPError) as exc:
            raise ToolError(str(exc)) from exc
        if args.get("save_to_table"):
            saved = await asyncio.to_thread(
                _save_leads, ctx.room_id, str(args["save_to_table"]), items, str(args.get("why") or "")
            )
            return json.dumps(
                {"od": since.isoformat(), "nalezeno": len(items), **saved, "poznamky": notes, "nezname_obce": unknown},
                ensure_ascii=False,
            )
        out = {"od": since.isoformat(), "pocet": len(items), "firmy": items[:200], "poznamky": notes}
        if unknown:
            out["nezname_obce"] = unknown
        return truncate(json.dumps(out, ensure_ascii=False), 50000)
