"""Rough travel times inside Czechia without a routing service: straight-line distance × road factor / speed.

Jan's decision: an estimate is enough ("stačí to odhadnout z mapy"). Data: all 6 255 Czech municipalities with
coordinates, district, population and RÚIAN code from Wikidata (CC0), in geodata/obce.json. Typical error
±20–30 % – good for "is it within 2 hours", not for an invoice.
Roads: ~1.3 × the straight line; the average speed grows with the
distance (local roads ~50 km/h, long trips mostly motorway ~95 km/h) plus 10 minutes to get going.
"""

import json
import math
from functools import lru_cache
from pathlib import Path
from typing import Any

from .db import fold

ROAD_FACTOR = 1.3
START_H = 1 / 6


class GeoError(ValueError):
    pass


@lru_cache(maxsize=1)
def _data() -> list[dict[str, Any]]:
    raw = json.loads((Path(__file__).parent / "geodata" / "obce.json").read_text(encoding="utf-8"))
    return [
        {"obec": n, "lat": la, "lon": lo, "okres": ok or n, "obyvatel": pop, "kod": kod}
        for n, la, lo, ok, pop, kod in raw["obce"]
    ]


def _norm(text: str) -> str:
    return " ".join(fold(str(text)).replace("-", " ").split())


def find(name: str, okres: str = "") -> dict[str, Any]:
    """The municipality; for names used several times the given district, else the biggest one."""
    key = _norm(name.split(",")[0].replace("okres", ""))
    if not key:
        raise GeoError("Empty place name")
    matches = [o for o in _data() if _norm(o["obec"]) == key]
    if not matches:
        # "Praha 5", "Plzeň-Bory" → the city
        base = key.split(" ")[0]
        matches = [o for o in _data() if _norm(o["obec"]) == base]
    if not matches:
        raise GeoError(f"Municipality '{name}' not found – give the municipality (obec) name")
    if okres:
        in_district = [o for o in matches if _norm(okres).replace("okres ", "") in _norm(o["okres"])]
        matches = in_district or matches
    return max(matches, key=lambda o: o["obyvatel"])


def km(a: dict[str, Any], b: dict[str, Any]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (a["lat"], a["lon"], b["lat"], b["lon"]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(h))


def estimate(a: dict[str, Any], b: dict[str, Any]) -> dict[str, float]:
    road = km(a, b) * ROAD_FACTOR
    speed = 50 + min(45.0, road * 0.35)
    return {"silnice_km": round(road, 1), "hodin": round(road / speed + (START_H if road > 1 else 0), 2)}


def area(city: str, hours: float, min_population: int = 2000) -> dict[str, Any]:
    """Districts and bigger towns reachable within `hours` by car from `city`."""
    home = find(city)
    districts: dict[str, dict[str, Any]] = {}
    towns = []
    for o in _data():
        e = estimate(home, o)
        if e["hodin"] > hours:
            continue
        d = districts.setdefault(o["okres"], {"okres": o["okres"], "obci": 0, "nejbliz_h": 99.0, "nejdal_h": 0.0})
        d["obci"] += 1
        d["nejbliz_h"] = min(d["nejbliz_h"], e["hodin"])
        d["nejdal_h"] = max(d["nejdal_h"], e["hodin"])
        if o["obyvatel"] >= min_population:
            towns.append({"obec": o["obec"], "okres": o["okres"], "obyvatel": o["obyvatel"], **e})
    towns.sort(key=lambda t: -t["obyvatel"])
    return {
        "z": home["obec"],
        "hodin": hours,
        "okresy": sorted(districts.values(), key=lambda d: d["nejbliz_h"]),
        "mesta": towns[:150],
        "poznamka": "Odhad z mapy: vzdušná čára × 1,3, rychlost 50–95 km/h podle vzdálenosti, +10 min. Chyba ±20–30 %.",
    }
