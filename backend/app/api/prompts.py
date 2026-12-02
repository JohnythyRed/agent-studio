"""Prompt library API: categories (kinds of agents) and prompts with their versions. Area 'prompts'."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..access import Principal
from ..db import get_db
from ..models import Agent, PromptCategory, PromptSnippet, PromptSnippetVersion, Room, User
from ..names import ensure_unique
from ..prompts import used_by
from .auth import current, require_auth

router = APIRouter(prefix="/api/prompts", tags=["prompts"], dependencies=[Depends(require_auth)])


class CategoryIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field("", max_length=1000)
    universal: bool = False


class SnippetIn(BaseModel):
    category_id: str
    name: str = Field(min_length=1, max_length=200)
    description: str = Field("", max_length=1000)
    content: str = Field("", max_length=20000)


def _may_view(p: Principal) -> None:
    # Room editors see the library to give prompts to their agents.
    if not (p.can("prompts", "view") or p.ids("rooms", "edit") != set()):
        raise HTTPException(403, "forbidden")


def _cat_out(db: Session, c: PromptCategory) -> dict:
    count = db.scalar(select(func.count(PromptSnippet.id)).where(PromptSnippet.category_id == c.id)) or 0
    return {
        "id": c.id,
        "name": c.name,
        "description": c.description,
        "universal": c.universal,
        "position": c.position,
        "prompts": count,
    }


def _snip_out(db: Session, s: PromptSnippet, p: Principal) -> dict:
    agents = used_by(db, s.id)
    rooms = {r.id: r.name for r in db.scalars(select(Room))}
    return {
        "id": s.id,
        "category_id": s.category_id,
        "name": s.name,
        "description": s.description,
        "content": s.content,
        "version": s.version,
        "updated_at": s.updated_at,
        "used_by": [
            {"agent_id": a.id, "agent": a.name, "room_id": a.room_id, "room": rooms.get(a.room_id, "")}
            for a in agents
            if p.can("rooms", "view", a.room_id)
        ],
    }


@router.get("")
def library(p: Principal = Depends(current), db: Session = Depends(get_db)):
    _may_view(p)
    cats = db.scalars(select(PromptCategory).order_by(PromptCategory.position, PromptCategory.name)).all()
    snips = db.scalars(select(PromptSnippet).order_by(PromptSnippet.name)).all()
    return {
        "categories": [_cat_out(db, c) for c in cats],
        "prompts": [_snip_out(db, s, p) for s in snips],
        "can_edit": p.can("prompts", "edit"),
    }


@router.post("/categories", status_code=201)
def create_category(body: CategoryIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    p.require("prompts", "edit")
    ensure_unique(db, PromptCategory.name, body.name, what="category")
    last = db.scalar(select(func.max(PromptCategory.position))) or 0
    c = PromptCategory(name=body.name.strip(), description=body.description, universal=body.universal)
    c.position = last + 1
    db.add(c)
    db.commit()
    return _cat_out(db, c)


@router.put("/categories/{category_id}")
def update_category(category_id: str, body: CategoryIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    p.require("prompts", "edit")
    c = db.get(PromptCategory, category_id)
    if c is None:
        raise HTTPException(404, "Category not found")
    ensure_unique(db, PromptCategory.name, body.name, exclude_id=c.id, what="category")
    c.name, c.description, c.universal = body.name.strip(), body.description, body.universal
    db.commit()
    return _cat_out(db, c)


@router.delete("/categories/{category_id}", status_code=204)
def delete_category(category_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    p.require("prompts", "edit")
    c = db.get(PromptCategory, category_id)
    if c is None:
        raise HTTPException(404, "Category not found")
    if db.scalar(select(func.count(PromptSnippet.id)).where(PromptSnippet.category_id == c.id)):
        raise HTTPException(400, "The category still has prompts – move or delete them first")
    for agent in db.scalars(select(Agent)):
        if category_id in (agent.prompt_categories or []):
            agent.prompt_categories = [x for x in agent.prompt_categories if x != category_id]
    db.delete(c)
    db.commit()


def _version(db: Session, s: PromptSnippet, p: Principal) -> None:
    db.add(PromptSnippetVersion(snippet_id=s.id, version=s.version, name=s.name, content=s.content, author=p.user_id))


@router.post("/snippets", status_code=201)
def create_snippet(body: SnippetIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    p.require("prompts", "edit")
    if db.get(PromptCategory, body.category_id) is None:
        raise HTTPException(400, "Category not found")
    ensure_unique(db, PromptSnippet.name, body.name, PromptSnippet.category_id == body.category_id, what="prompt")
    s = PromptSnippet(**body.model_dump(), created_by=p.user_id)
    s.name = s.name.strip()
    db.add(s)
    db.flush()
    _version(db, s, p)
    db.commit()
    return _snip_out(db, s, p)


@router.put("/snippets/{snippet_id}")
def update_snippet(snippet_id: str, body: SnippetIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """Saves a new version; every agent with the prompt uses the new text from its next run."""
    p.require("prompts", "edit")
    s = db.get(PromptSnippet, snippet_id)
    if s is None:
        raise HTTPException(404, "Prompt not found")
    if db.get(PromptCategory, body.category_id) is None:
        raise HTTPException(400, "Category not found")
    ensure_unique(
        db, PromptSnippet.name, body.name, PromptSnippet.category_id == body.category_id, exclude_id=s.id, what="prompt"
    )
    changed = (body.content, body.name.strip()) != (s.content, s.name)
    s.category_id, s.name, s.description, s.content = (
        body.category_id,
        body.name.strip(),
        body.description,
        body.content,
    )
    if changed:
        s.version += 1
        _version(db, s, p)
    db.commit()
    return _snip_out(db, s, p)


@router.delete("/snippets/{snippet_id}", status_code=204)
def delete_snippet(snippet_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    p.require("prompts", "edit")
    s = db.get(PromptSnippet, snippet_id)
    if s is None:
        raise HTTPException(404, "Prompt not found")
    for agent in used_by(db, s.id):
        agent.prompts = [x for x in agent.prompts if x != s.id]
    db.delete(s)
    db.commit()


@router.get("/snippets/{snippet_id}/versions")
def snippet_versions(snippet_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    _may_view(p)
    names = {u.id: u.display_name or u.username for u in db.scalars(select(User))}
    rows = db.scalars(
        select(PromptSnippetVersion)
        .where(PromptSnippetVersion.snippet_id == snippet_id)
        .order_by(PromptSnippetVersion.version.desc())
    )
    return [
        {
            "version": v.version,
            "name": v.name,
            "content": v.content,
            "author": names.get(v.author or "", ""),
            "created_at": v.created_at,
        }
        for v in rows
    ]
