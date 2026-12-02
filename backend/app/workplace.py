"""Workplace measurements -> draft protocol (noise, dust, lighting, microclimate). Code does every calculation.

Only measurements of WORKPLACES (no person, no physiology – that would be health data). Input CSV columns:
pracoviste, velicina, hodnota, jednotka, doba_expozice_h. Limits come from a JSON table (one entry per quantity:
popis, jednotka, typ max|min|range, limit / min / max, predpis, jistota "ověřeno"|"OVĚŘIT"). A limit marked
OVĚŘIT is still compared, but the protocol says it must be checked against the regulation.

Exposure to an 8-hour shift: noise LAeq,8h = LAeq,T + 10·log10(T/8); dust c8 = c·T/8 (time-weighted average with
zero exposure for the rest of the shift); other quantities are compared as measured.
The model may only write the verbal summary; render() refuses a summary with a number that is not in the table.
"""

import csv
import io
import json
import math
import re
from pathlib import Path
from typing import Any


class ProtocolError(ValueError):
    pass


def load_limits(path: Path) -> dict[str, dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return {row["velicina"]: row for row in data["limity"]}


def _num(value: str) -> float:
    try:
        return float(str(value).replace(",", ".").strip())
    except ValueError as exc:
        raise ProtocolError(f"'{value}' is not a number") from exc


def evaluate(csv_text: str, limits: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    rows = list(csv.DictReader(io.StringIO(csv_text.lstrip("﻿"))))
    if not rows:
        raise ProtocolError("The CSV has no rows")
    out = []
    for i, r in enumerate(rows, 1):
        q = (r.get("velicina") or "").strip()
        lim = limits.get(q)
        if lim is None:
            raise ProtocolError(f"Row {i}: unknown quantity '{q}' – known: {', '.join(limits)}")
        value, hours = _num(r["hodnota"]), _num(r.get("doba_expozice_h") or 8)
        if hours <= 0 or hours > 24:
            raise ProtocolError(f"Row {i}: exposure time must be 0–24 h")
        if lim.get("prepocet") == "hluk_8h":
            compared = value + 10 * math.log10(hours / 8)
        elif lim.get("prepocet") == "prumer_8h":
            compared = value * hours / 8
        else:
            compared = value
        compared = round(compared, 1)
        kind = lim["typ"]
        if kind == "max":
            exceeded, limit_text = compared > lim["limit"], f"≤ {lim['limit']:g}"
        elif kind == "min":
            exceeded, limit_text = compared < lim["min"], f"≥ {lim['min']:g}"
        else:
            exceeded = not (lim["min"] <= compared <= lim["max"])
            limit_text = f"{lim['min']:g}–{lim['max']:g}"
        if kind == "max":
            load = compared / lim["limit"]
        elif kind == "min":
            load = lim["min"] / compared if compared else 9.99
        else:
            load = max(compared / lim["max"], lim["min"] / compared if compared else 9.99)
        out.append(
            {
                "radek": i,
                "vyuziti_limitu_pct": round(load * 100),
                "pracoviste": r["pracoviste"].strip(),
                "velicina": q,
                "popis": lim["popis"],
                "hodnota": value,
                "jednotka": lim["jednotka"],
                "doba_h": hours,
                "hodnota_porovnana": compared,
                "limit": limit_text,
                "prekroceno": exceeded,
                "predpis": lim["predpis"],
                "jistota": lim["jistota"],
            }
        )
    return out


def allowed_numbers(rows: list[dict[str, Any]]) -> set[str]:
    nums = {str(len(rows)), str(sum(r["prekroceno"] for r in rows))}
    for r in rows:
        for v in (r["hodnota"], r["hodnota_porovnana"], r["doba_h"], r["radek"]):
            nums |= {f"{v:g}", f"{float(v):.1f}", f"{float(v):.0f}"}
        nums |= set(re.findall(r"\d+(?:[.,]\d+)?", r["limit"] + " " + r["predpis"] + " " + r["popis"]))
    return {n.replace(",", ".") for n in nums}


def check_summary(summary: str, rows: list[dict[str, Any]]) -> list[str]:
    """Numbers in the summary that are not in the table (an empty list = OK)."""
    ok = allowed_numbers(rows)
    found = [n.replace(",", ".") for n in re.findall(r"(?<![\w/])\d+(?:[.,]\d+)?", summary)]
    return sorted({n for n in found if n not in ok and n.rstrip("0").rstrip(".") not in ok})


def render(rows: list[dict[str, Any]], summary: str, title: str, path: Path) -> Path:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from fpdf import FPDF

    from .documents import _font_dir

    bad = check_summary(summary, rows)
    if bad:
        raise ProtocolError("The summary contains numbers that are not in the table: " + ", ".join(bad))
    chart = path.with_suffix(".png")
    fig, ax = plt.subplots(figsize=(7.5, 3.2), dpi=150)
    labels = [f"{r['pracoviste'][:18]}\n{r['velicina']}" for r in rows]
    colors = ["#d6402f" if r["prekroceno"] else "#2f9e44" for r in rows]
    # Quantities have different units, so the chart shows how much of the limit each value uses (100 % = limit).
    ax.bar(range(len(rows)), [r["vyuziti_limitu_pct"] for r in rows], color=colors)
    ax.axhline(100, color="#555555", linewidth=1, linestyle="--")
    ax.set_xticks(range(len(rows)), labels, fontsize=6)
    ax.set_ylabel("% limitu", fontsize=7)
    ax.set_title("Využití limitu (100 % = limit; červeně = překročení)", fontsize=9)
    ax.tick_params(axis="y", labelsize=7)
    fig.tight_layout()
    fig.savefig(chart)
    plt.close(fig)

    pdf = FPDF()
    fonts = _font_dir()
    pdf.add_font("DejaVu", "", f"{fonts}/DejaVuSans.ttf")
    pdf.add_font("DejaVu", "B", f"{fonts}/DejaVuSans-Bold.ttf")

    def watermark():
        with pdf.local_context(text_color=(214, 64, 47), fill_opacity=0.25):
            pdf.set_font("DejaVu", "B", 24)
            text = "NÁVRH – vyžaduje schválení odborníkem"
            with pdf.rotation(35, pdf.w / 2, pdf.h / 2):
                pdf.text((pdf.w - pdf.get_string_width(text)) / 2, pdf.h / 2, text)

    pdf.add_page()
    pdf.set_font("DejaVu", "B", 15)
    pdf.multi_cell(0, 8, new_x="LMARGIN", new_y="NEXT", text=title)
    pdf.set_font("DejaVu", "", 9)
    pdf.multi_cell(
        0,
        5,
        "Návrh protokolu z měření pracovního prostředí (DEMO, vymyšlená data). Výpočty a porovnání "
        "s limity provedl program; slovní shrnutí napsala AI a kontrolou prošla jen čísla z tabulky. "
        "Před vydáním musí protokol zkontrolovat a podepsat odborník.",
    )
    pdf.ln(2)
    widths = (34, 20, 24, 12, 22, 18, 60)
    head = ("Pracoviště", "Veličina", "Naměřeno", "Doba h", "Porovnáno", "Limit", "Předpis")
    pdf.set_font("DejaVu", "B", 7)
    for w, h in zip(widths, head, strict=True):
        pdf.cell(w, 6, h, border=1)
    pdf.ln()
    pdf.set_font("DejaVu", "", 7)
    for r in rows:
        fill = r["prekroceno"]
        pdf.set_fill_color(250, 215, 210) if fill else pdf.set_fill_color(255, 255, 255)
        cells = (
            r["pracoviste"][:28],
            r["velicina"],
            f"{r['hodnota']:g} {r['jednotka']}",
            f"{r['doba_h']:g}",
            f"{r['hodnota_porovnana']:g}" + (" !" if fill else ""),
            r["limit"],
            ("OVĚŘIT: " if r["jistota"] != "ověřeno" else "") + r["predpis"],
        )
        for w, c in zip(widths, cells, strict=True):
            while c and pdf.get_string_width(c) > w - 2:
                c = c[:-2] + "…"
            pdf.cell(w, 6, c, border=1, fill=True)
        pdf.ln()
    pdf.ln(3)
    pdf.image(str(chart), w=185)
    pdf.ln(2)
    pdf.set_font("DejaVu", "B", 10)
    pdf.cell(
        0, 6, f"Shrnutí – překročení: {sum(r['prekroceno'] for r in rows)} z {len(rows)}", new_x="LMARGIN", new_y="NEXT"
    )
    pdf.ln(1)
    pdf.set_font("DejaVu", "", 9)
    pdf.multi_cell(0, 5, new_x="LMARGIN", new_y="NEXT", text=summary)
    pdf.ln(2)
    pdf.set_font("DejaVu", "", 7)
    pdf.multi_cell(
        0,
        4,
        "Limity označené OVĚŘIT je nutné před vydáním ověřit v aktuálním znění předpisu "
        "(nařízení vlády č. 361/2007 Sb., příslušné ČSN).",
    )
    watermark()  # last, so it lies over the table (translucent)
    pdf.output(str(path))
    chart.unlink(missing_ok=True)
    return path
