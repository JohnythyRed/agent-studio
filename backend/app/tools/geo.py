"""Travel-time estimates inside Czechia (geo_cz.py): the area a company serves and the distance to a customer."""

import json
from typing import Any

from .. import geo_cz
from ..plugins import register_tool
from .base import Tool, ToolContext, ToolError, truncate


@register_tool
class TravelArea(Tool):
    name = "travel_area"
    description = (
        "Which districts (okresy) and towns are within N hours by car from a Czech municipality – an estimate "
        "from the map (straight line × 1.3, 50–95 km/h by distance), about ±20–30 %. Use it to turn "
        "'dojezd 2 h z Plzně' into a list of places to search in."
    )
    label = {"cs": "Dojezd: oblast", "en": "Travel area"}
    parameters = {
        "type": "object",
        "properties": {
            "city": {"type": "string"},
            "hours": {"type": "number", "minimum": 0.1, "maximum": 6},
            "min_population": {"type": "integer", "description": "Towns from this size (default 2000)"},
        },
        "required": ["city", "hours"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        try:
            out = geo_cz.area(str(args["city"]), float(args["hours"]), int(args.get("min_population") or 2000))
        except geo_cz.GeoError as exc:
            raise ToolError(str(exc)) from exc
        return truncate(json.dumps(out, ensure_ascii=False), 30000)


@register_tool
class TravelEstimate(Tool):
    name = "travel_estimate"
    description = (
        "Estimated road distance (km) and time (hours) between two Czech municipalities – for 'is it within our "
        "area' and for the transport price in an offer. An estimate, about ±20–30 %."
    )
    label = {"cs": "Dojezd: vzdálenost", "en": "Travel estimate"}
    parameters = {
        "type": "object",
        "properties": {
            "from": {"type": "string"},
            "to": {"type": "string"},
            "to_district": {"type": "string", "description": "District, when the name exists several times"},
        },
        "required": ["from", "to"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        try:
            a, b = geo_cz.find(str(args["from"])), geo_cz.find(str(args["to"]), str(args.get("to_district") or ""))
        except geo_cz.GeoError as exc:
            raise ToolError(str(exc)) from exc
        return json.dumps(
            {"z": a["obec"], "do": f"{b['obec']} (okres {b['okres']})", **geo_cz.estimate(a, b)}, ensure_ascii=False
        )
