"""Plain-text extraction from uploaded documents (PDF, DOCX, HTML, Markdown/TXT, CSV)."""

import csv
import io
from dataclasses import dataclass
from pathlib import Path

from bs4 import BeautifulSoup

SUPPORTED = {".pdf", ".docx", ".html", ".htm", ".md", ".markdown", ".txt", ".csv"}


class ExtractionError(Exception):
    pass


@dataclass
class Section:
    text: str
    page: int | None = None


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1250", "latin-1"):  # cp1250: older Czech Windows files
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _pdf(data: bytes) -> list[Section]:
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(data))
    except Exception as exc:
        raise ExtractionError(f"Cannot read PDF: {exc}") from exc
    sections = [Section((page.extract_text() or "").strip(), page=i) for i, page in enumerate(reader.pages, 1)]
    if not any(s.text for s in sections):
        raise ExtractionError("The PDF contains no extractable text (scanned images need OCR).")
    return sections


def _docx(data: bytes) -> list[Section]:
    import docx

    try:
        document = docx.Document(io.BytesIO(data))
    except Exception as exc:
        raise ExtractionError(f"Cannot read DOCX: {exc}") from exc
    from docx.table import Table

    lines: list[str] = []
    # Paragraphs and tables in document order, as Markdown.
    for block in document.iter_inner_content():
        if isinstance(block, Table):
            rows = [[cell.text.strip().replace("\n", " ").replace("|", "\\|") for cell in r.cells] for r in block.rows]
            if rows:
                md = ["| " + " | ".join(rows[0]) + " |", "|" + "---|" * len(rows[0])]
                md += ["| " + " | ".join(r) + " |" for r in rows[1:]]
                lines.append("\n" + "\n".join(md) + "\n")
            continue
        text = block.text.strip()
        if not text:
            continue
        style = (block.style.name or "").lower() if block.style is not None else ""
        level = next((int(ch) for ch in style if ch.isdigit()), 0)
        if ("heading" in style or "nadpis" in style) and level:
            lines.append(f"\n{'#' * min(level, 6)} {text}\n")
        elif style == "title":
            lines.append(f"\n# {text}\n")
        elif "list number" in style:
            lines.append(f"1. {text}")
        elif "list" in style:
            lines.append(f"- {text}")
        else:
            lines.append(text + "\n")
    return [Section("\n".join(lines).strip())]


def _html(data: bytes) -> list[Section]:
    soup = BeautifulSoup(data, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "nav", "footer"]):
        tag.decompose()
    for level in range(1, 7):
        for h in soup.find_all(f"h{level}"):
            h.replace_with(f"\n\n{'#' * level} {h.get_text(' ', strip=True)}\n\n")
    text = soup.get_text("\n")
    lines = [line.strip() for line in text.splitlines()]
    out, blank = [], False
    for line in lines:
        if line:
            out.append(line)
            blank = False
        elif not blank:
            out.append("")
            blank = True
    return [Section("\n".join(out).strip())]


def _csv(data: bytes) -> list[Section]:
    text = _decode(data)
    try:
        dialect = csv.Sniffer().sniff(text[:5000], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = list(csv.reader(io.StringIO(text), dialect))
    if not rows:
        return [Section("")]
    header, body = rows[0], rows[1:]
    # One row per paragraph so chunks never cut a record in half.
    records = ["; ".join(f"{h}: {v}" for h, v in zip(header, row, strict=False) if v.strip()) for row in body]
    return [Section("\n\n".join(r for r in records if r))]


def extract(path: Path, filename: str) -> list[Section]:
    ext = Path(filename).suffix.lower()
    if ext not in SUPPORTED:
        raise ExtractionError(f"Unsupported file type '{ext}'. Supported: {', '.join(sorted(SUPPORTED))}")
    data = path.read_bytes()
    if ext == ".pdf":
        return _pdf(data)
    if ext == ".docx":
        return _docx(data)
    if ext in (".html", ".htm"):
        return _html(data)
    if ext == ".csv":
        return _csv(data)
    return [Section(_decode(data).strip())]


def join_sections(sections: list[Section]) -> tuple[str, list[int]]:
    """Full text for reading, plus the start offset of every page (empty for non-paged files)."""
    parts, offsets, pos = [], [], 0
    paged = any(s.page for s in sections)
    for s in sections:
        offsets.append(pos)
        parts.append(s.text)
        pos += len(s.text) + 2
    return "\n\n".join(parts), offsets if paged else []
