"""Tools that produce finished documents in the room workspace."""

import asyncio
from pathlib import Path
from typing import Any

from ..documents import to_csv, to_docx, to_html, to_pdf, to_xlsx
from ..plugins import register_tool
from .base import Tool, ToolContext, ToolError, safe_path

DOC_FORMATS = {".docx", ".pdf", ".html", ".md"}


def _target(ctx: ToolContext, rel: str, allowed: set[str]) -> Path:
    path = safe_path(ctx.workspace, rel)
    if path.suffix.lower() not in allowed:
        raise ToolError(f"The file name must end with one of: {', '.join(sorted(allowed))}")
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


@register_tool
class CreateDocument(Tool):
    name = "create_document"
    description = (
        "Create a finished document from Markdown in the shared workspace. The format follows the file "
        "extension: .docx (Word), .pdf, .html or .md. Supports headings, paragraphs, bold/italic, bullet "
        "and numbered lists, tables and code blocks. The user can preview and download it."
    )
    label = {"cs": "Vytvořit dokument", "en": "Create document"}
    parameters = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "e.g. reports/analysis.docx"},
            "content": {"type": "string", "description": "The document in Markdown"},
            "title": {"type": "string"},
        },
        "required": ["path", "content"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        path = _target(ctx, args["path"], DOC_FORMATS)
        content = args["content"]
        title = args.get("title") or path.stem
        ext = path.suffix.lower()
        try:
            if ext == ".docx":
                await asyncio.to_thread(to_docx, content, path)
            elif ext == ".pdf":
                await asyncio.to_thread(to_pdf, content, path, title)
            elif ext == ".html":
                path.write_text(to_html(content, title), encoding="utf-8")
            else:
                path.write_text(content, encoding="utf-8")
        except ToolError:
            raise
        except Exception as exc:
            raise ToolError(f"Could not create {ext[1:].upper()}: {exc}") from exc
        return f"Created {args['path']} ({path.stat().st_size // 1024 + 1} kB)."


@register_tool
class CreateSpreadsheet(Tool):
    name = "create_spreadsheet"
    description = (
        "Create a spreadsheet in the shared workspace: .xlsx (Excel, one or more sheets, first row is the "
        "header) or .csv. Numbers given as text are stored as numbers."
    )
    label = {"cs": "Vytvořit tabulku", "en": "Create spreadsheet"}
    parameters = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "e.g. data/prices.xlsx"},
            "sheets": {
                "type": "array",
                "description": "Sheets; for .csv only the first is used",
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "rows": {"type": "array", "items": {"type": "array", "items": {}}},
                    },
                    "required": ["rows"],
                },
            },
        },
        "required": ["path", "sheets"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        path = _target(ctx, args["path"], {".xlsx", ".csv"})
        sheets = args.get("sheets") or []
        if not sheets or not isinstance(sheets, list):
            raise ToolError("Provide at least one sheet with rows.")
        try:
            if path.suffix.lower() == ".csv":
                to_csv(sheets[0].get("rows") or [], path)
            else:
                await asyncio.to_thread(to_xlsx, sheets, path)
        except Exception as exc:
            raise ToolError(f"Could not create the spreadsheet: {exc}") from exc
        rows = sum(len(s.get("rows") or []) for s in sheets)
        return f"Created {args['path']} ({len(sheets)} sheet(s), {rows} rows)."
