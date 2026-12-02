"""E-shop prices by code, without AI (room "Ceny konkurence"): read a product page's structured data and suggest
a new price within the minimum margin.

Price sources in a page, first found wins: JSON-LD schema.org Product/Offer (price, priceCurrency, availability,
gtin13/gtin/ean, sku), then microdata (itemprop="price"), then meta product:price:amount / og:price:amount.
Pages without structured data are reported as "no price found" – an agent may read them, but the daily run
stays code only.
"""

import json
import math
import re
from typing import Any

from bs4 import BeautifulSoup

IN_STOCK = ("InStock", "LimitedAvailability")


def _num(value: Any) -> float | None:
    if value is None:
        return None
    text = re.sub(r"[^\d,.\-]", "", str(value)).replace(",", ".")
    if text.count(".") > 1:  # 1.299.00 -> 1299.00
        head, _, tail = text.rpartition(".")
        text = head.replace(".", "") + "." + tail
    try:
        return float(text)
    except ValueError:
        return None


def _products(node: Any):
    if isinstance(node, list):
        for x in node:
            yield from _products(x)
    elif isinstance(node, dict):
        kind = node.get("@type")
        kinds = kind if isinstance(kind, list) else [kind]
        if "Product" in kinds:
            yield node
        for key in ("@graph", "mainEntity", "itemListElement", "item"):
            if key in node:
                yield from _products(node[key])


def parse(html: str) -> dict[str, Any]:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or "")
        except (json.JSONDecodeError, TypeError):
            continue
        for p in _products(data):
            offers = p.get("offers") or {}
            offer = offers[0] if isinstance(offers, list) and offers else offers
            if isinstance(offer, dict) and offer.get("@type") == "AggregateOffer":
                price = _num(offer.get("lowPrice"))
            else:
                price = _num((offer or {}).get("price")) if isinstance(offer, dict) else None
            if price is None:
                continue
            avail = str((offer or {}).get("availability") or "")
            return {
                "nazev": p.get("name"),
                "cena": price,
                "mena": (offer or {}).get("priceCurrency") or "CZK",
                "skladem": None
                if not avail
                else avail.rstrip("/").rsplit("/", 1)[-1] in ("InStock", "LimitedAvailability"),
                "ean": p.get("gtin13") or p.get("gtin") or p.get("ean"),
                "kod": p.get("sku") or p.get("mpn"),
                "zdroj_dat": "json-ld",
            }
    tag = soup.find(attrs={"itemprop": "price"})
    if tag is not None:
        price = _num(tag.get("content") or tag.get_text())
        if price is not None:
            return {
                "nazev": None,
                "cena": price,
                "mena": "CZK",
                "skladem": None,
                "ean": None,
                "kod": None,
                "zdroj_dat": "microdata",
            }
    for prop in ("product:price:amount", "og:price:amount"):
        tag = soup.find("meta", attrs={"property": prop})
        if tag is not None and _num(tag.get("content")) is not None:
            return {
                "nazev": None,
                "cena": _num(tag.get("content")),
                "mena": "CZK",
                "skladem": None,
                "ean": None,
                "kod": None,
                "zdroj_dat": "meta",
            }
    return {"cena": None, "chyba": "Stránka nemá strukturovaná data o ceně"}


def suggest(own_price: float, cost: float, min_margin_pct: float, competitors: list[float]) -> dict[str, Any]:
    """A new price within the minimum margin (margin = (price - cost) / price). Never below the floor."""
    floor = cost / (1 - min_margin_pct / 100) if min_margin_pct < 100 else math.inf
    floor = math.ceil(floor)
    prices = sorted(p for p in competitors if p and p > 0)
    if not prices:
        return {"akce": "beze změny", "nova_cena": own_price, "proc": "Žádná cena konkurence"}
    cheapest = prices[0]
    margin = lambda p: round((p - cost) / p * 100, 1)  # noqa: E731
    if own_price > cheapest:
        target = max(floor, math.floor(cheapest) - 1)
        if target >= own_price:
            return {
                "akce": "beze změny",
                "nova_cena": own_price,
                "marze_pct": margin(own_price),
                "proc": f"Konkurence je levnější ({cheapest:g}), ale níž už nejde kvůli minimální marži",
            }
        return {
            "akce": "zlevnit",
            "nova_cena": target,
            "marze_pct": margin(target),
            "proc": f"Nejlevnější konkurent {cheapest:g}; "
            + ("na hranici marže" if target == floor else "o 1 Kč pod ním"),
        }
    if own_price < cheapest * 0.95:
        target = math.floor(cheapest) - 1
        return {
            "akce": "zdražit",
            "nova_cena": target,
            "marze_pct": margin(target),
            "proc": f"Jsme o víc než 5 % levnější než nejlevnější konkurent ({cheapest:g})",
        }
    return {"akce": "beze změny", "nova_cena": own_price, "marze_pct": margin(own_price), "proc": "Cena odpovídá trhu"}
