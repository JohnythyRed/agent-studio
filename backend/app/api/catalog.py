"""Shared catalog (catalog.py): browse in any building, copy into it; publish and remove = alpha administrators."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import buildings, catalog
from ..access import Principal
from ..accounts import get_account
from ..alpha_db import AlphaSession, CatalogItem, record
from ..db import get_db
from .auth import current, require_auth

router = APIRouter(prefix="/api/catalog", tags=["catalog"], dependencies=[Depends(require_auth)])

Kind = Literal["template", "prompt", "custom_tool"]
# The area that decides who sees (view) and copies (edit) items of a kind.
AREA = {"template": "templates", "prompt": "prompts", "custom_tool": "custom_tools"}


class PublishIn(BaseModel):
    kind: Kind
    source_id: str


def _out(item: CatalogItem, p: Principal, detail: bool = False) -> dict:
    out = {
        "id": item.id,
        "kind": item.kind,
        "name": item.name,
        "description": item.description,
        "version": item.version,
        "source_building_name": item.source_building_name,
        "published_by_name": item.published_by_name,
        "updated_at": item.updated_at,
        "can_install": p.can(AREA[item.kind], "edit"),
        "can_remove": p.is_alpha,
    }
    data = item.data or {}
    if item.kind == "template":
        tpl = data.get("template") or {}
        out["summary"] = {
            "strategy": (tpl.get("room") or {}).get("strategy"),
            "agents": [a.get("name") for a in tpl.get("agents") or []],
        }
    elif item.kind == "prompt":
        out["summary"] = {"category": (data.get("category") or {}).get("name", "")}
    else:
        out["summary"] = {"tool_kind": data.get("kind"), "secret_names": data.get("secret_names") or []}
    if detail:
        out["data"] = data
    return out


def _visible(p: Principal, kind: str) -> bool:
    area = AREA[kind]
    return p.can(area, "view") or (kind == "template" and p.can("rooms", "edit"))


def _item(item_id: str, p: Principal) -> CatalogItem:
    with AlphaSession() as adb:
        item = adb.get(CatalogItem, item_id)
        if item is not None:
            adb.expunge(item)
    if item is None or not _visible(p, item.kind):
        raise HTTPException(404, "Catalog item not found")
    return item


@router.get("")
def list_items(p: Principal = Depends(current)):
    with AlphaSession() as adb:
        items = list(adb.scalars(select(CatalogItem).order_by(CatalogItem.kind, CatalogItem.name)))
    return [_out(i, p) for i in items if _visible(p, i.kind)]


@router.get("/{item_id}")
def get_item(item_id: str, p: Principal = Depends(current)):
    return _out(_item(item_id, p), p, detail=True)


@router.post("", status_code=201)
def publish(body: PublishIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    if not p.is_alpha:
        raise HTTPException(403, "Only alpha administrators publish to the catalog")
    try:
        name, description, data = catalog.payload(db, body.kind, body.source_id)
    except catalog.CatalogError as exc:
        raise HTTPException(404, str(exc)) from exc
    account = get_account(p.user_id) if p.user_id else None
    who = (account.display_name or account.username) if account else ""
    building = buildings.current()
    item = catalog.publish(body.kind, name, description, data, building, p.user_id, who)
    record("catalog:publish", account, building.id, f"{body.kind}: {name}", version=item.version)
    return _out(item, p, detail=True)


@router.delete("/{item_id}", status_code=204)
def remove(item_id: str, p: Principal = Depends(current)):
    if not p.is_alpha:
        raise HTTPException(403, "Only alpha administrators remove catalog items")
    with AlphaSession() as adb:
        item = adb.get(CatalogItem, item_id)
        if item is None:
            raise HTTPException(404, "Catalog item not found")
        target = f"{item.kind}: {item.name}"
        adb.delete(item)
        adb.commit()
    record("catalog:remove", get_account(p.user_id) if p.user_id else None, None, target)


@router.post("/{item_id}/install", status_code=201)
def install(item_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """Copy the item into this building (an independent copy)."""
    item = _item(item_id, p)
    p.require(AREA[item.kind], "edit")
    try:
        return catalog.install(db, item, p.user_id)
    except catalog.CatalogError as exc:
        db.rollback()
        raise HTTPException(400, str(exc)) from exc
