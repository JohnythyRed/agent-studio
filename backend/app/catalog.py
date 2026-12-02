"""Shared catalog across buildings: alpha administrators publish templates, prompts and custom tools from a building;
any building copies them into itself (an independent copy – later catalog versions do not change it).

Items live in the alpha DB (`CatalogItem`). What is published never carries secrets or building ids: a custom tool
keeps only the names of its secrets (filled in after copying) and never its private-network right.
"""

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import custom_tools as ct
from .alpha_db import AlphaSession, CatalogItem
from .db import fold
from .models import CustomTool, PromptCategory, PromptSnippet, PromptSnippetVersion
from .names import taken, unique_name
from .plugins import TOOLS
from .room_io import _template_doc, save_template

KINDS = ("template", "prompt", "custom_tool")


class CatalogError(ValueError):
    pass


def payload(db: Session, kind: str, source_id: str) -> tuple[str, str, dict[str, Any]]:
    """(name, description, data) of a building's item, as it goes into the catalog."""
    if kind == "template":
        doc = _template_doc(source_id)
        if doc is None:
            raise CatalogError("Saved template not found (built-in templates are in every building already)")
        return doc["name"], doc.get("description", ""), {"template": doc["data"]}
    if kind == "prompt":
        snippet = db.get(PromptSnippet, source_id)
        if snippet is None:
            raise CatalogError("Prompt not found")
        cat = db.get(PromptCategory, snippet.category_id)
        return (
            snippet.name,
            snippet.description,
            {
                "content": snippet.content,
                "category": {
                    "name": cat.name if cat else "",
                    "description": cat.description if cat else "",
                    "universal": bool(cat and cat.universal),
                },
            },
        )
    if kind == "custom_tool":
        tool = db.get(CustomTool, source_id)
        if tool is None:
            raise CatalogError("Tool not found")
        data = {
            "name": tool.name,
            "label": tool.label,
            "kind": tool.kind,
            "params": tool.params or [],
            "config": tool.config or {},
            "requires_approval": tool.requires_approval,
            "secret_names": sorted(ct.secrets_of(tool)),
        }
        return tool.label or tool.name, tool.description, data
    raise CatalogError(f"Unknown kind '{kind}'")


def publish(
    kind: str, name: str, description: str, data: dict, building, account_id: str | None, account_name: str
) -> CatalogItem:
    """A new item, or a new version of the one with the same kind and name."""
    with AlphaSession() as adb:
        item = next(
            (i for i in adb.scalars(select(CatalogItem).where(CatalogItem.kind == kind)) if fold(i.name) == fold(name)),
            None,
        )
        if item is None:
            item = CatalogItem(kind=kind, name=name, version=1)
            adb.add(item)
        elif item.data != data or item.description != description:
            item.version += 1
        item.description, item.data = description, json.loads(json.dumps(data))
        item.source_building_id, item.source_building_name = building.id, building.name
        item.published_by, item.published_by_name = account_id, account_name
        adb.commit()
        adb.refresh(item)
        adb.expunge(item)
        return item


def _tool_name(db: Session, wanted: str) -> str:
    base = wanted if ct.NAME.match(wanted) else "catalog_tool"
    candidate, n = base, 1
    while candidate in TOOLS or taken(db, CustomTool.name, candidate):
        n += 1
        suffix = f"_{n}"
        candidate = base[: 48 - len(suffix)] + suffix
    return candidate


def install(db: Session, item: CatalogItem, user_id: str | None) -> dict[str, Any]:
    """Copies the item into the current building; returns {kind, id, name, …}."""
    data = item.data or {}
    if item.kind == "template":
        summary = save_template(item.name, item.description, data["template"], user_id)
        return {"kind": "template", "id": summary["id"], "name": summary["name"]}
    if item.kind == "prompt":
        meta = data.get("category") or {}
        cat_name = (meta.get("name") or "Katalog").strip()
        cat = next((c for c in db.scalars(select(PromptCategory)) if fold(c.name) == fold(cat_name)), None)
        if cat is None:
            last = max((c.position for c in db.scalars(select(PromptCategory))), default=0)
            cat = PromptCategory(
                name=cat_name,
                description=meta.get("description", ""),
                universal=bool(meta.get("universal")),
                position=last + 1,
            )
            db.add(cat)
            db.flush()
        name = unique_name(db, PromptSnippet.name, item.name, PromptSnippet.category_id == cat.id, limit=200)
        snippet = PromptSnippet(
            category_id=cat.id,
            name=name,
            description=item.description,
            content=data.get("content", ""),
            created_by=user_id,
        )
        db.add(snippet)
        db.flush()
        db.add(
            PromptSnippetVersion(snippet_id=snippet.id, version=1, name=name, content=snippet.content, author=user_id)
        )
        db.commit()
        return {"kind": "prompt", "id": snippet.id, "name": name, "category_id": cat.id}
    if item.kind == "custom_tool":
        secret_names = [str(n) for n in data.get("secret_names") or []]
        try:
            params = ct.check_params(data.get("params") or [])
            config = ct.check_config(data.get("kind", "http"), data.get("config") or {}, params, set(secret_names))
        except ct.CustomToolError as exc:
            raise CatalogError(str(exc)) from exc
        tool = CustomTool(
            name=_tool_name(db, str(data.get("name") or "")),
            label=data.get("label", ""),
            description=item.description,
            kind=data.get("kind", "http"),
            params=params,
            config=config,
            requires_approval=bool(data.get("requires_approval", True)),
            allow_private=False,
            # Off until its secrets are filled in.
            enabled=not secret_names,
            created_by=user_id,
            version=1,
        )
        db.add(tool)
        db.commit()
        return {"kind": "custom_tool", "id": tool.id, "name": tool.name, "secret_names": secret_names}
    raise CatalogError(f"Unknown kind '{item.kind}'")
