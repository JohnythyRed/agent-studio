"""Turning agent-written Markdown into documents (DOCX, PDF, HTML) and rows into spreadsheets."""

import csv
import io
import os
import re
from pathlib import Path

import markdown as md

HTML_STYLE = """
body { font-family: -apple-system, "Segoe UI", Roboto, sans-serif; max-width: 820px; margin: 40px auto;
       padding: 0 20px; line-height: 1.55; color: #1b1b26; }
h1, h2, h3 { line-height: 1.25; } table { border-collapse: collapse; margin: 1em 0; }
th, td { border: 1px solid #d8d8e0; padding: 6px 10px; text-align: left; } th { background: #f3f3f8; }
code { background: #f3f3f8; padding: 1px 4px; border-radius: 4px; }
pre { background: #f3f3f8; padding: 12px; border-radius: 8px; overflow: auto; }
blockquote { border-left: 3px solid #d8d8e0; margin: 1em 0; padding-left: 12px; color: #555; }
"""


def markdown_to_html_body(text: str) -> str:
    return md.markdown(text, extensions=["tables", "fenced_code", "sane_lists"])


def to_html(text: str, title: str) -> str:
    return (
        f'<!doctype html>\n<html><head><meta charset="utf-8"><title>{title}</title>'
        f"<style>{HTML_STYLE}</style></head><body>\n{markdown_to_html_body(text)}\n</body></html>\n"
    )


# --- DOCX ----------------------------------------------------------------------------

_INLINE = re.compile(r"(\*\*[^*]+\*\*|\*[^*]+\*|`[^`]+`)")


def _add_inline(paragraph, text: str) -> None:
    for part in _INLINE.split(text):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**"):
            paragraph.add_run(part[2:-2]).bold = True
        elif part.startswith("`") and part.endswith("`"):
            run = paragraph.add_run(part[1:-1])
            run.font.name = "Consolas"
        elif part.startswith("*") and part.endswith("*") and len(part) > 2:
            paragraph.add_run(part[1:-1]).italic = True
        else:
            paragraph.add_run(part)


def _table_cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def to_docx(text: str, path: Path) -> None:
    import docx

    document = docx.Document()
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            i += 1
            continue
        if stripped.startswith("```"):
            code = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code.append(lines[i])
                i += 1
            p = document.add_paragraph()
            run = p.add_run("\n".join(code))
            run.font.name = "Consolas"
            i += 1
            continue
        if m := re.match(r"^(#{1,6})\s+(.*)", stripped):
            document.add_heading(m.group(2), level=min(len(m.group(1)), 4))
        elif stripped.startswith("|") and i + 1 < len(lines) and re.match(r"^\|?\s*:?-{2,}", lines[i + 1].strip()):
            header = _table_cells(stripped)
            rows = []
            i += 2
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(_table_cells(lines[i]))
                i += 1
            table = document.add_table(rows=1, cols=len(header))
            table.style = "Table Grid"
            for cell, value in zip(table.rows[0].cells, header, strict=False):
                cell.text = ""
                cell.paragraphs[0].add_run(value).bold = True
            for row in rows:
                cells = table.add_row().cells
                for cell, value in zip(cells, row, strict=False):
                    cell.text = ""
                    _add_inline(cell.paragraphs[0], value)
            continue
        elif m := re.match(r"^[-*+]\s+(.*)", stripped):
            _add_inline(document.add_paragraph(style="List Bullet"), m.group(1))
        elif m := re.match(r"^\d+[.)]\s+(.*)", stripped):
            _add_inline(document.add_paragraph(style="List Number"), m.group(1))
        elif stripped.startswith(">"):
            p = document.add_paragraph(style="Quote")
            _add_inline(p, stripped.lstrip("> "))
        else:
            # Join consecutive plain lines into one paragraph.
            para = [stripped]
            while (
                i + 1 < len(lines)
                and lines[i + 1].strip()
                and not re.match(r"^(#{1,6}\s|[-*+]\s|\d+[.)]\s|>|\||```)", lines[i + 1].strip())
            ):
                i += 1
                para.append(lines[i].strip())
            _add_inline(document.add_paragraph(), " ".join(para))
        i += 1
    document.save(path)


# --- PDF -------------------------------------------------------------------------------


def _font_dir() -> str:
    # matplotlib ships DejaVu fonts, which cover Czech and most other scripts.
    import matplotlib

    return os.path.join(matplotlib.get_data_path(), "fonts", "ttf")


def to_pdf(text: str, path: Path, title: str) -> None:
    from fpdf import FPDF

    pdf = FPDF()
    fonts = _font_dir()
    pdf.add_font("DejaVu", "", os.path.join(fonts, "DejaVuSans.ttf"))
    pdf.add_font("DejaVu", "B", os.path.join(fonts, "DejaVuSans-Bold.ttf"))
    pdf.add_font("DejaVu", "I", os.path.join(fonts, "DejaVuSans-Oblique.ttf"))
    pdf.add_font("DejaVu", "BI", os.path.join(fonts, "DejaVuSans-BoldOblique.ttf"))
    pdf.set_title(title)
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()
    pdf.set_font("DejaVu", size=11)
    html = markdown_to_html_body(text)
    # fpdf2's HTML renderer handles headings, lists, tables, bold/italic; code blocks become plain text.
    html = re.sub(r"<pre><code[^>]*>", "<pre>", html).replace("</code></pre>", "</pre>")
    pdf.write_html(html, font_family="DejaVu", table_line_separators=True)
    pdf.output(str(path))


# --- spreadsheets -------------------------------------------------------------------------


def to_xlsx(sheets: list[dict], path: Path) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    wb.remove(wb.active)
    for sheet in sheets:
        ws = wb.create_sheet(str(sheet.get("name") or f"Sheet{len(wb.sheetnames) + 1}")[:31])
        rows = sheet.get("rows") or []
        for row in rows:
            ws.append([_cell(v) for v in row])
        if rows and sheet.get("header", True):
            for cell in ws[1]:
                cell.font = Font(bold=True)
            ws.freeze_panes = "A2"
        for column in ws.columns:
            width = max((len(str(c.value)) for c in column if c.value is not None), default=8)
            ws.column_dimensions[column[0].column_letter].width = min(max(width + 2, 8), 60)
    wb.save(path)


def to_csv(rows: list[list], path: Path) -> None:
    buf = io.StringIO()
    csv.writer(buf).writerows(rows)
    path.write_text(buf.getvalue(), encoding="utf-8-sig")  # BOM: Excel opens Czech text correctly


def _cell(value):
    if isinstance(value, str):
        stripped = value.strip().replace(" ", "")
        if re.fullmatch(r"-?\d+", stripped):
            return int(stripped)
        if re.fullmatch(r"-?\d+[.,]\d+", stripped):
            return float(stripped.replace(",", "."))
    return value


# --- previews ---------------------------------------------------------------------------

TEXT_PREVIEW_CHARS = 300_000
TABLE_PREVIEW_ROWS = 300


def preview(path: Path) -> dict:
    """A JSON-safe preview of a workspace file for the UI."""
    ext = path.suffix.lower()
    size = path.stat().st_size
    base = {"name": path.name, "size": size}
    if ext in (".png", ".jpg", ".jpeg", ".gif", ".webp"):
        return {**base, "kind": "image"}
    if ext == ".pdf":
        return {**base, "kind": "pdf"}
    if ext in (".md", ".markdown"):
        return {**base, "kind": "markdown", "content": path.read_text(errors="replace")[:TEXT_PREVIEW_CHARS]}
    if ext in (".html", ".htm"):
        return {**base, "kind": "html", "content": path.read_text(errors="replace")[:TEXT_PREVIEW_CHARS]}
    if ext in (".csv", ".tsv"):
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        try:
            dialect = csv.Sniffer().sniff(text[:5000], delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel
        rows = list(csv.reader(io.StringIO(text), dialect))
        return {
            **base,
            "kind": "table",
            "sheets": [{"name": path.name, "rows": rows[:TABLE_PREVIEW_ROWS]}],
            "truncated": len(rows) > TABLE_PREVIEW_ROWS,
        }
    if ext == ".xlsx":
        from openpyxl import load_workbook

        wb = load_workbook(path, read_only=True, data_only=True)
        sheets = []
        for ws in wb.worksheets[:10]:
            rows = []
            for row in ws.iter_rows(values_only=True):
                rows.append(["" if v is None else str(v) for v in row])
                if len(rows) >= TABLE_PREVIEW_ROWS:
                    break
            sheets.append({"name": ws.title, "rows": rows})
        return {**base, "kind": "table", "sheets": sheets}
    if ext == ".docx":
        from .knowledge.extract import extract

        return {**base, "kind": "markdown", "content": extract(path, path.name)[0].text[:TEXT_PREVIEW_CHARS]}
    try:
        text = path.read_bytes()[: TEXT_PREVIEW_CHARS * 2].decode("utf-8")
    except UnicodeDecodeError:
        return {**base, "kind": "binary"}
    return {**base, "kind": "text", "content": text[:TEXT_PREVIEW_CHARS]}
