"""Price calculation for offers – done by code from the company's price list (company profile → ceník).

The model only maps the enquiry to price-list codes and quantities (schema `quote` in business_data.py);
this module multiplies, adds surcharges, transport and VAT. When a quantity is not known exactly the model gives
`mnozstvi_max` and the result is a range ("45–55 tis. podle …").
Transport: `doprava_kc_km` × road kilometres from the company (one way; the return trip is in the rate).
"""

from typing import Any

from . import business_data


class QuoteError(ValueError):
    pass


def _round(x: float) -> float:
    return round(x + 1e-9, 2)


def calculate(profile: dict[str, Any], quote: dict[str, Any]) -> dict[str, Any]:
    problems = business_data.validate("quote", quote)
    if problems:
        raise QuoteError("; ".join(problems))
    cenik = profile.get("cenik") or {}
    items = {str(p.get("kod", "")).strip().upper(): p for p in cenik.get("polozky") or [] if p.get("kod")}
    if not items:
        raise QuoteError("The price list in the company profile is empty – fill in Profil firmy → Ceník")
    lines, lo, hi = [], 0.0, 0.0
    for row in quote["polozky"]:
        code = row["kod"].strip().upper()
        item = items.get(code)
        if item is None:
            raise QuoteError(f"Code '{row['kod']}' is not in the price list – codes: {', '.join(items)}")
        price = float(item.get("cena") or 0)
        qty, qmax = float(row["mnozstvi"]), float(row.get("mnozstvi_max") or row["mnozstvi"])
        if qmax < qty:
            raise QuoteError(f"{code}: mnozstvi_max is smaller than mnozstvi")
        lines.append(
            {
                "kod": code,
                "nazev": item.get("nazev", ""),
                "jednotka": item.get("jednotka", ""),
                "cena_za_jednotku": price,
                "mnozstvi": qty if qmax == qty else f"{qty:g}–{qmax:g}",
                "celkem": _round(price * qty) if qmax == qty else f"{_round(price * qty):g}–{_round(price * qmax):g}",
                "poznamka": row.get("poznamka") or "",
            }
        )
        lo += price * qty
        hi += price * qmax
    surcharges = {str(s.get("nazev", "")).strip().lower(): s for s in cenik.get("prirazky") or [] if s.get("nazev")}
    applied = []
    base_lo, base_hi = lo, hi
    for name in quote.get("prirazky") or []:
        s = surcharges.get(str(name).strip().lower())
        if s is None:
            raise QuoteError(f"Surcharge '{name}' is not in the price list – names: {', '.join(surcharges) or '-'}")
        pct = float(s.get("procento") or 0)
        applied.append({"nazev": s["nazev"], "procento": pct, "celkem": _round(base_lo * pct / 100)})
        lo += base_lo * pct / 100
        hi += base_hi * pct / 100
    km = float(quote.get("doprava_km") or 0)
    transport = _round(km * float(cenik.get("doprava_kc_km") or 0))
    lo, hi = lo + transport, hi + transport
    minimum = float((profile.get("obor") or {}).get("min_zakazka_kc") or 0)
    below_minimum = hi < minimum
    vat_pct = float(cenik.get("dph_pct") if cenik.get("dph_pct") is not None else 21)
    return {
        "radky": lines,
        "prirazky": applied,
        "doprava": {"km": km, "kc_km": float(cenik.get("doprava_kc_km") or 0), "celkem": transport},
        "bez_dph": _round(lo) if lo == hi else {"od": _round(lo), "do": _round(hi)},
        "dph_pct": vat_pct,
        "s_dph": _round(lo * (1 + vat_pct / 100))
        if lo == hi
        else {"od": _round(lo * (1 + vat_pct / 100)), "do": _round(hi * (1 + vat_pct / 100))},
        "platnost_dni": int(cenik.get("platnost_dni") or 30),
        "pod_minimem": below_minimum,
        "poznamka": f"Pod minimální zakázkou {minimum:g} Kč" if below_minimum else "",
    }
