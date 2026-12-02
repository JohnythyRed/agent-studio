"""Workplace measurement protocol tools (workplace.py): evaluate by code, then render the PDF draft."""

import asyncio
import json
from typing import Any

from .. import workplace
from ..plugins import register_tool
from .base import Tool, ToolContext, ToolError, safe_path


def _rows(args: dict[str, Any], ctx: ToolContext) -> list[dict[str, Any]]:
    csv_path = safe_path(ctx.workspace, str(args.get("csv") or ""))
    limits_path = safe_path(ctx.workspace, str(args.get("limits") or "konfigurace/limity.json"))
    if not csv_path.is_file():
        raise ToolError(f"CSV '{args.get('csv')}' is not in the workspace")
    if not limits_path.is_file():
        raise ToolError(f"Limits table '{limits_path.name}' is not in the workspace")
    try:
        return workplace.evaluate(csv_path.read_text(encoding="utf-8"), workplace.load_limits(limits_path))
    except workplace.ProtocolError as exc:
        raise ToolError(str(exc)) from exc


@register_tool
class WorkplaceEvaluate(Tool):
    name = "workplace_evaluate"
    description = (
        "Evaluate a CSV of WORKPLACE measurements (noise, dust, lighting, temperature, humidity – never people) "
        "against the limits table by code: converts exposure to an 8-hour shift, marks every exceeded limit and "
        "limits that must be verified (OVĚŘIT). Returns the table – use only these numbers in your summary."
    )
    label = {"cs": "Měření pracoviště: vyhodnotit", "en": "Workplace measurements: evaluate"}
    parameters = {
        "type": "object",
        "properties": {"csv": {"type": "string"}, "limits": {"type": "string"}},
        "required": ["csv"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        rows = await asyncio.to_thread(_rows, args, ctx)
        exceeded = [r for r in rows if r["prekroceno"]]
        return json.dumps(
            {"pocet_mereni": len(rows), "pocet_prekroceni": len(exceeded), "tabulka": rows}, ensure_ascii=False
        )


@register_tool
class WorkplaceProtocol(Tool):
    name = "workplace_protocol"
    description = (
        "Render the draft protocol PDF (watermark NÁVRH, table with highlighted exceedances, chart, your summary). "
        "The summary is checked by code: any number that is not in the table makes it fail – then fix the summary."
    )
    label = {"cs": "Měření pracoviště: protokol PDF", "en": "Workplace measurements: protocol PDF"}
    requires_approval_default = False
    parameters = {
        "type": "object",
        "properties": {
            "csv": {"type": "string"},
            "limits": {"type": "string"},
            "summary": {"type": "string", "description": "Verbal summary in Czech, 3–6 sentences"},
            "title": {"type": "string"},
            "path": {"type": "string", "description": "e.g. protokoly/navrh-protokolu.pdf"},
        },
        "required": ["csv", "summary", "path"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        rows = await asyncio.to_thread(_rows, args, ctx)
        out = safe_path(ctx.workspace, str(args["path"]))
        out.parent.mkdir(parents=True, exist_ok=True)
        title = str(args.get("title") or "Návrh protokolu z měření pracovního prostředí")
        try:
            await asyncio.to_thread(workplace.render, rows, str(args["summary"]), title, out)
        except workplace.ProtocolError as exc:
            raise ToolError(str(exc)) from exc
        return f"Saved {args['path']} ({sum(r['prekroceno'] for r in rows)} exceedance(s) highlighted)."
