"""File tools confined to the room's workspace directory."""

from typing import Any

from ..plugins import register_tool
from .base import Tool, ToolContext, ToolError, safe_path, truncate


@register_tool
class ListFiles(Tool):
    name = "list_files"
    description = "List files and folders in the shared workspace (relative path, default '.')."
    label = {"cs": "Výpis souborů", "en": "List files"}
    parameters = {
        "type": "object",
        "properties": {"path": {"type": "string", "description": "Folder relative to the workspace"}},
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        folder = safe_path(ctx.workspace, args.get("path") or ".")
        if not folder.is_dir():
            raise ToolError(f"'{args.get('path')}' is not a folder")
        entries = []
        for p in sorted(folder.iterdir()):
            rel = p.relative_to(ctx.workspace.resolve())
            entries.append(f"{rel}/" if p.is_dir() else f"{rel} ({p.stat().st_size} B)")
        return "\n".join(entries) or "(empty)"


@register_tool
class ReadFile(Tool):
    name = "read_file"
    description = "Read a text file from the shared workspace."
    label = {"cs": "Čtení souboru", "en": "Read file"}
    parameters = {
        "type": "object",
        "properties": {"path": {"type": "string"}},
        "required": ["path"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        path = safe_path(ctx.workspace, args["path"])
        if not path.is_file():
            raise ToolError(f"File '{args['path']}' does not exist")
        return truncate(path.read_text(errors="replace"))


@register_tool
class WriteFile(Tool):
    name = "write_file"
    description = "Create or overwrite a text file in the shared workspace."
    label = {"cs": "Zápis souboru", "en": "Write file"}
    requires_approval_default = True
    parameters = {
        "type": "object",
        "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
        "required": ["path", "content"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        path = safe_path(ctx.workspace, args["path"])
        if path == ctx.workspace.resolve():
            raise ToolError("A file name is required")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(args["content"])
        return f"Wrote {len(args['content'])} characters to {args['path']}"
