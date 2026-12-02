"""Document extraction tools: read any document as text (OCR for scans and photos) and validate extracted data.

The model does the understanding in small steps with a strict JSON output; code does the reading and the checks:
  read_document  – PDF (text layer, else OCR), scan/photo (OCR, Czech + English), DOCX, HTML, e-mail (.eml), text
  validate_data  – JSON schema + checks by code (business_data.py); the answer lists what to fix
OCR needs `tesseract` (+ `pdftoppm` for scanned PDFs) – installed in the Docker image.
"""

import asyncio
import email
import json
import shutil
import subprocess
import tempfile
from email import policy
from pathlib import Path
from typing import Any

from .. import business_data
from ..knowledge.extract import ExtractionError, extract
from ..plugins import register_tool
from .base import Tool, ToolContext, ToolError, safe_path, truncate

IMAGES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp", ".bmp"}
OCR_PAGES = 15
OCR_TIMEOUT = 120
MIN_TEXT_PER_PAGE = 40  # less than this on average = a scan without a text layer


def _ocr_image(path: Path) -> str:
    if not shutil.which("tesseract"):
        raise ToolError("OCR is not installed here (tesseract) – this file is a scan or photo")
    out = subprocess.run(
        ["tesseract", str(path), "stdout", "-l", "ces+eng"], capture_output=True, text=True, timeout=OCR_TIMEOUT
    )
    if out.returncode != 0:
        raise ToolError(f"OCR failed: {out.stderr.strip()[:300]}")
    return out.stdout


def _ocr_pdf(path: Path) -> list[str]:
    if not shutil.which("pdftoppm"):
        raise ToolError("OCR of scanned PDFs is not installed here (pdftoppm)")
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(
            ["pdftoppm", "-r", "200", "-png", "-f", "1", "-l", str(OCR_PAGES), str(path), f"{tmp}/p"],
            capture_output=True,
            timeout=OCR_TIMEOUT,
            check=False,
        )
        return [_ocr_image(page) for page in sorted(Path(tmp).glob("p*.png"))]


def _eml(path: Path) -> str:
    msg = email.message_from_bytes(path.read_bytes(), policy=policy.default)
    body = msg.get_body(preferencelist=("plain", "html"))
    text = body.get_content() if body is not None else ""
    head = "\n".join(f"{h}: {msg.get(h)}" for h in ("From", "To", "Date", "Subject") if msg.get(h))
    files = [p.get_filename() for p in msg.iter_attachments() if p.get_filename()]
    return head + ("\nAttachments: " + ", ".join(files) if files else "") + "\n\n" + str(text)


def read(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in IMAGES:
        return "[OCR]\n" + _ocr_image(path)
    if ext == ".eml":
        return _eml(path)
    try:
        sections = extract(path, path.name)
    except ExtractionError as exc:
        raise ToolError(str(exc)) from exc
    if ext == ".pdf":
        text_len = sum(len(s.text.strip()) for s in sections)
        if text_len < MIN_TEXT_PER_PAGE * max(1, len(sections)):
            pages = _ocr_pdf(path)
            return "\n\n".join(f"[page {i} – OCR]\n{t}" for i, t in enumerate(pages, 1))
        return "\n\n".join(f"[page {s.page}]\n{s.text}" if s.page else s.text for s in sections)
    return "\n\n".join(s.text for s in sections)


@register_tool
class ReadDocument(Tool):
    name = "read_document"
    description = (
        "Read a document from the room's workspace as text: PDF (text, or OCR when it is a scan), photos and "
        "scans (OCR, Czech + English), DOCX, HTML, e-mails (.eml), text and CSV. Pages are marked [page N] – "
        "cite them. OCR text may contain mistakes: check numbers against each other."
    )
    label = {"cs": "Přečíst dokument (i sken)", "en": "Read document (incl. scans)"}
    parameters = {
        "type": "object",
        "properties": {"path": {"type": "string", "description": "Workspace path, e.g. mail/12/faktura.pdf"}},
        "required": ["path"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        path = safe_path(ctx.workspace, str(args.get("path") or ""))
        if not path.is_file():
            raise ToolError(f"'{args.get('path')}' does not exist in the workspace")
        try:
            text = await asyncio.to_thread(read, path)
        except subprocess.TimeoutExpired as exc:
            raise ToolError("Reading took too long") from exc
        return truncate(text.strip() or "(no text found)", 80000)


@register_tool
class ValidateData(Tool):
    name = "validate_data"
    description = (
        "Check extracted or produced data by code before you use it: JSON schema plus rules (invoice totals and "
        "VAT, IČO check digit, a source for every lead and contact, dates). Answers OK or a list of problems – fix "
        "them (look at the document again) and validate again; never invent a value to pass. Schemas: "
        + ", ".join(business_data.SCHEMAS)
        + ". Ask with schema_only=true to see a schema."
    )
    label = {"cs": "Zkontrolovat data", "en": "Validate data"}
    parameters = {
        "type": "object",
        "properties": {
            "schema": {"type": "string", "enum": list(business_data.SCHEMAS)},
            "data": {"description": "The object (or a list of objects) to check"},
            "schema_only": {"type": "boolean"},
        },
        "required": ["schema"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        name = str(args.get("schema") or "")
        if name not in business_data.SCHEMAS:
            raise ToolError(f"Unknown schema – one of {', '.join(business_data.SCHEMAS)}")
        if args.get("schema_only"):
            return json.dumps(business_data.SCHEMAS[name], ensure_ascii=False, indent=1)
        data = args.get("data")
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except json.JSONDecodeError as exc:
                raise ToolError(f"data is not valid JSON: {exc}") from exc
        items = data if isinstance(data, list) else [data]
        report = []
        for i, item in enumerate(items, 1):
            problems = business_data.validate(name, item)
            label = f"#{i}" if len(items) > 1 else name
            report.append(f"{label}: OK" if not problems else f"{label}: " + "; ".join(problems))
        ok = all(line.endswith(": OK") for line in report)
        return ("ALL OK\n" if ok else "FIX AND VALIDATE AGAIN\n") + "\n".join(report)
