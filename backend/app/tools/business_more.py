"""Code tools of the standalone business rooms: shop prices, repricing, accounting export, tender filter, calendar."""

import asyncio
import json
import re
import uuid
from datetime import UTC, date, datetime
from typing import Any

import httpx

from .. import accounting_export, business_data, company, shop_prices, webpolicy
from ..db import SessionLocal
from ..plugins import register_tool
from .base import Tool, ToolContext, ToolError, safe_path, truncate
from .web import _check_public


@register_tool
class ProductPrice(Tool):
    name = "product_price"
    description = (
        "Read a product's price, availability and EAN from an e-shop page by code (schema.org structured data) – "
        "no AI, honours robots.txt and waits between requests to one shop. Give up to 30 product URLs. A page "
        "without structured data returns an error for that URL."
    )
    label = {"cs": "Cena produktu z e-shopu", "en": "Product price from a shop"}
    parameters = {
        "type": "object",
        "properties": {"urls": {"type": "array", "items": {"type": "string"}}},
        "required": ["urls"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        out = []
        async with httpx.AsyncClient(
            transport=webpolicy.TRANSPORT,
            timeout=20,
            follow_redirects=True,
            headers={"User-Agent": webpolicy.USER_AGENT},
        ) as client:
            for url in (args.get("urls") or [])[:30]:
                try:
                    await asyncio.to_thread(_check_public, url)
                    await webpolicy.polite(url)
                    resp = await client.get(url)
                    resp.raise_for_status()
                    item = shop_prices.parse(resp.text[:3_000_000])
                except (ToolError, webpolicy.Disallowed, httpx.HTTPError) as exc:
                    item = {"cena": None, "chyba": str(exc)[:200]}
                out.append({"url": url, **item, "zjisteno": datetime.now(UTC).isoformat(timespec="minutes")})
        return truncate(json.dumps(out, ensure_ascii=False), 40000)


@register_tool
class RepriceSuggest(Tool):
    name = "reprice_suggest"
    description = (
        "Suggest a new price by code: own price, purchase cost, minimum margin % (default from the company profile) "
        "and competitors' prices. Never goes below the margin floor. Only a suggestion – changes go through propose."
    )
    label = {"cs": "Návrh přecenění", "en": "Repricing suggestion"}
    parameters = {
        "type": "object",
        "properties": {
            "items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "produkt": {"type": "string"},
                        "cena": {"type": "number"},
                        "nakupni_cena": {"type": "number"},
                        "min_marze_pct": {"type": "number"},
                        "konkurence": {"type": "array", "items": {"type": "number"}},
                    },
                    "required": ["produkt", "cena", "nakupni_cena", "konkurence"],
                },
            }
        },
        "required": ["items"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        with SessionLocal() as db:
            default = float((company.get(db).get("trh") or {}).get("min_marze_pct") or 15)
        out = []
        for it in args.get("items") or []:
            margin = float(it.get("min_marze_pct") or default)
            out.append(
                {
                    "produkt": it["produkt"],
                    "cena": it["cena"],
                    "min_marze_pct": margin,
                    **shop_prices.suggest(
                        float(it["cena"]),
                        float(it["nakupni_cena"]),
                        margin,
                        [float(x) for x in it.get("konkurence") or []],
                    ),
                }
            )
        return json.dumps(out, ensure_ascii=False, indent=1)


@register_tool
class AccountingExport(Tool):
    name = "accounting_export"
    description = (
        "Write validated received invoices (schema invoice) as an import file for POHODA or Money S3 into the "
        "workspace (exports/…xml). Every invoice is validated by code first; invalid ones are not exported. "
        "Before the first real use the client's accountant does a test import."
    )
    label = {"cs": "Export do Pohody / Money S3", "en": "Export to Pohoda / Money S3"}
    parameters = {
        "type": "object",
        "properties": {
            "format": {"type": "string", "enum": ["pohoda", "money"]},
            "invoices": {"type": "array", "items": {"type": "object"}},
            "predkontace": {"type": "string"},
            "stredisko": {"type": "string"},
            "path": {"type": "string", "description": "default exports/<format>-<date>.xml"},
        },
        "required": ["format", "invoices"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        good, bad = [], []
        for inv in args.get("invoices") or []:
            problems = business_data.validate("invoice", inv)
            (bad if problems else good).append((inv, problems))
        if not good:
            raise ToolError("No valid invoice to export: " + "; ".join("; ".join(p) for _, p in bad)[:2000])
        invoices = [i for i, _ in good]
        with SessionLocal() as db:
            ico = (company.get(db).get("firma") or {}).get("ico", "")
        fmt = args["format"]
        xml = (
            accounting_export.pohoda(invoices, ico, args.get("predkontace", ""), args.get("stredisko", ""))
            if fmt == "pohoda"
            else accounting_export.money_s3(invoices, args.get("predkontace", ""), args.get("stredisko", ""))
        )
        rel = args.get("path") or f"exports/{fmt}-{date.today().isoformat()}.xml"
        path = safe_path(ctx.workspace, rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(xml, encoding="utf-8")
        msg = f"Exported {len(invoices)} invoice(s) to {rel}."
        if bad:
            msg += " NOT exported (fix first): " + "; ".join(
                f"{(i.get('cislo') or '?')}: {', '.join(p)}" for i, p in bad
            )
        return msg


@register_tool
class TenderFilter(Tool):
    name = "tender_filter"
    description = (
        "Coarse filter of public tenders by code before any AI reading: CPV code prefixes, regions (kraje / NUTS "
        "text match), value range and an open deadline. Defaults come from the company profile (obor.cpv, "
        "oblast.regiony). Give the tenders you collected: [{nazev, url, cpv: [...], misto, hodnota_kc, lhuta}]."
    )
    label = {"cs": "Filtr veřejných zakázek", "en": "Tender filter"}
    parameters = {
        "type": "object",
        "properties": {
            "tenders": {"type": "array", "items": {"type": "object"}},
            "cpv": {"type": "array", "items": {"type": "string"}},
            "regions": {"type": "array", "items": {"type": "string"}},
            "min_value": {"type": "number"},
            "max_value": {"type": "number"},
        },
        "required": ["tenders"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        with SessionLocal() as db:
            p = company.get(db)
        cpv = [
            re.sub(r"\D", "", c).rstrip("0") or "0" for c in (args.get("cpv") or (p.get("obor") or {}).get("cpv") or [])
        ]
        regions = [r.lower() for r in (args.get("regions") or (p.get("oblast") or {}).get("regiony") or [])]
        today = date.today().isoformat()
        keep, drop = [], []
        for t in args.get("tenders") or []:
            why = []
            codes = [re.sub(r"\D", "", str(c)) for c in t.get("cpv") or []]
            if cpv and codes and not any(c.startswith(pref) for c in codes for pref in cpv):
                why.append("CPV mimo obor")
            place = str(t.get("misto") or "").lower()
            if regions and place and not any(r in place or place in r for r in regions):
                why.append("mimo region")
            value = t.get("hodnota_kc")
            if isinstance(value, int | float):
                if args.get("min_value") and value < args["min_value"]:
                    why.append("pod minimální hodnotou")
                if args.get("max_value") and value > args["max_value"]:
                    why.append("nad maximální hodnotou")
            if t.get("lhuta") and str(t["lhuta"])[:10] < today:
                why.append("lhůta uplynula")
            (drop if why else keep).append({**t, **({"proc": ", ".join(why)} if why else {})})
        return truncate(json.dumps({"vybrano": keep, "vyrazeno": drop}, ensure_ascii=False), 50000)


@register_tool
class CalendarIcs(Tool):
    name = "calendar_ics"
    description = (
        "Write deadlines as a calendar file (.ics) into the workspace – the client imports it into Google / "
        "Outlook calendar. Each event: title, date (YYYY-MM-DD), optional time (HH:MM), description, url."
    )
    label = {"cs": "Termíny do kalendáře (.ics)", "en": "Deadlines to calendar (.ics)"}
    parameters = {
        "type": "object",
        "properties": {
            "events": {"type": "array", "items": {"type": "object"}},
            "path": {"type": "string", "description": "e.g. kalendar/zakazky.ics"},
        },
        "required": ["events", "path"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        def esc(t: Any) -> str:
            return str(t or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")

        lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Agent Studio//CZ", "CALSCALE:GREGORIAN"]
        n = 0
        for e in args.get("events") or []:
            day = str(e.get("date") or "")[:10]
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
                continue
            d = day.replace("-", "")
            lines += [
                "BEGIN:VEVENT",
                f"UID:{uuid.uuid4().hex}@agent-studio",
                f"DTSTAMP:{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}",
            ]
            if e.get("time") and re.fullmatch(r"\d{1,2}:\d{2}", str(e["time"])):
                h, m = str(e["time"]).split(":")
                lines.append(f"DTSTART;TZID=Europe/Prague:{d}T{int(h):02d}{m}00")
            else:
                lines.append(f"DTSTART;VALUE=DATE:{d}")
            lines += [f"SUMMARY:{esc(e.get('title'))}", f"DESCRIPTION:{esc(e.get('description'))}"]
            if e.get("url"):
                lines.append(f"URL:{esc(e['url'])}")
            lines += [
                "BEGIN:VALARM",
                "TRIGGER:-P2D",
                "ACTION:DISPLAY",
                f"DESCRIPTION:{esc(e.get('title'))}",
                "END:VALARM",
                "END:VEVENT",
            ]
            n += 1
        lines.append("END:VCALENDAR")
        path = safe_path(ctx.workspace, str(args["path"]))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
        return f"{n} event(s) written to {args['path']} (reminder 2 days before)."
