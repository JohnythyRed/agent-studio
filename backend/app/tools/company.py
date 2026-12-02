"""Company profile tools: rooms read the client's profile; the onboarding agent proposes changes (company.py)."""

import asyncio
import json
from typing import Any

from .. import company
from ..db import SessionLocal
from ..plugins import register_tool
from .base import Tool, ToolContext, ToolError, truncate


def _read(section: str) -> str:
    with SessionLocal() as db:
        profile = company.get(db)
    if section:
        if section not in company.SECTIONS:
            raise ToolError(f"Unknown section '{section}' – sections: {', '.join(company.SECTIONS)}")
        profile = {section: profile.get(section, {})}
    if not any(profile.values()):
        return "The company profile is empty here. Ask the user (or the onboarding room) to fill it in."
    return truncate(json.dumps(profile, ensure_ascii=False, indent=1), 60000)


def _update(changes: Any) -> str:
    with SessionLocal() as db:
        try:
            profile = company.save(db, changes, merge=True)
        except company.ProfileError as exc:
            raise ToolError(str(exc)) from exc
    return "Saved. " + company.summary(profile)


@register_tool
class CompanyProfile(Tool):
    name = "company_profile"
    description = (
        "Read the client's company profile: trade, area, target customers, tone, price list, references, "
        "lead sources, competitors and learned criteria. Use it instead of guessing anything about the company. "
        "Sections: " + company.schema_text()
    )
    label = {"cs": "Profil firmy: číst", "en": "Company profile: read"}
    parameters = {
        "type": "object",
        "properties": {"section": {"type": "string", "description": "One section id; empty = everything"}},
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        return await asyncio.to_thread(_read, str(args.get("section") or ""))


@register_tool
class CompanyProfileUpdate(Tool):
    name = "company_profile_update"
    description = (
        "Change fields of the company profile (only the fields you give; an empty value clears a field). "
        "Tables are replaced as a whole – send all rows. Write only what the user told you or confirmed. "
        'Shape: {"changes": {"<section>": {"<field>": value}}}. Sections and fields: ' + company.schema_text()
    )
    label = {"cs": "Profil firmy: upravit", "en": "Company profile: update"}
    requires_approval_default = True
    parameters = {
        "type": "object",
        "properties": {"changes": {"type": "object"}},
        "required": ["changes"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        return await asyncio.to_thread(_update, args.get("changes"))


@register_tool
class QuoteCalculate(Tool):
    name = "quote_calculate"
    description = (
        "Calculate an offer by code from the company's price list: give price-list codes and quantities "
        "(mnozstvi_max for a range when a dimension is not known yet), names of surcharges and the road distance "
        "in km (travel_estimate). Returns lines, transport, totals without and with VAT and the validity. Never "
        "compute or change prices yourself – only use this result."
    )
    label = {"cs": "Spočítat nabídku z ceníku", "en": "Calculate offer"}
    parameters = {
        "type": "object",
        "properties": {"quote": {"type": "object", "description": "schema 'quote': {polozky, prirazky, doprava_km}"}},
        "required": ["quote"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        from .. import quote

        def calc() -> dict[str, Any]:
            with SessionLocal() as db:
                return quote.calculate(company.get(db), args.get("quote") or {})

        try:
            result = await asyncio.to_thread(calc)
        except quote.QuoteError as exc:
            raise ToolError(str(exc)) from exc
        return json.dumps(result, ensure_ascii=False, indent=1)
