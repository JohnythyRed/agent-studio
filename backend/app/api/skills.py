"""Skills API (skills.py): the building's skills, the built-in library, import from GitHub or a file. Area 'skills'."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import skills as sk
from ..access import Principal
from ..db import get_db
from ..models import Agent, Room, Skill, User
from .auth import current, require_auth

router = APIRouter(prefix="/api/skills", tags=["skills"], dependencies=[Depends(require_auth)])


class SkillIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    description: str = Field(min_length=1, max_length=1000)
    body: str = Field(min_length=1, max_length=sk.MAX_BODY)
    files: dict[str, str] = Field(default_factory=dict)
    enabled: bool = True
    # Only the agent's own invocation flag is editable here; other front matter is kept.
    user_invoked: bool = False


class ImportIn(BaseModel):
    url: str = Field(min_length=3, max_length=500)
    names: list[str] | None = None  # None = all found
    language_note: bool = True


def _may_view(p: Principal) -> None:
    # Room editors see the skills to give them to their agents.
    if not (p.can("skills", "view") or p.ids("rooms", "edit") != set()):
        raise HTTPException(403, "forbidden")


def _usage(db: Session) -> dict[str, dict[str, list[str]]]:
    used: dict[str, dict[str, list[str]]] = {}
    for a in db.scalars(select(Agent)):
        for sid in a.skills or []:
            used.setdefault(sid, {"agents": [], "rooms": []})["agents"].append(a.name)
    for r in db.scalars(select(Room).where(Room.deleted_at.is_(None))):
        for sid in (r.config or {}).get("skills") or []:
            used.setdefault(sid, {"agents": [], "rooms": []})["rooms"].append(r.name)
    return used


def _out(db: Session, s: Skill, p: Principal, detail: bool = False, used: dict | None = None) -> dict[str, Any]:
    author = db.get(User, s.created_by) if s.created_by else None
    out: dict[str, Any] = {
        "id": s.id,
        "name": s.name,
        "description": s.description,
        "enabled": s.enabled,
        "version": s.version,
        "source": s.source or {},
        "user_invoked": bool((s.meta or {}).get("disable-model-invocation")),
        "files": sorted((s.files or {}).keys()),
        "used_by": (used if used is not None else _usage(db)).get(s.id, {"agents": [], "rooms": []}),
        "created_by_name": (author.display_name or author.username) if author else None,
        "updated_at": s.updated_at,
        "can_edit": p.can("skills", "edit"),
    }
    if detail:
        out["body"] = s.body
        out["file_contents"] = s.files or {}
        out["meta"] = s.meta or {}
    return out


def _skill(db: Session, skill_id: str) -> Skill:
    s = db.get(Skill, skill_id)
    if s is None:
        raise HTTPException(404, "Skill not found")
    return s


def _installed(db: Session, specs: list[sk.SkillSpec]) -> list[dict[str, Any]]:
    existing = {s.name: s for s in db.scalars(select(Skill))}
    out = []
    for spec in specs:
        cur = existing.get(spec.name)
        out.append(
            {
                **spec.summary(),
                "installed": cur is not None,
                # The library text differs from the installed one (ignoring an added language note).
                "changed": cur is not None and sk.with_language_note(cur.body) != sk.with_language_note(spec.body),
            }
        )
    return out


@router.get("")
def list_skills(p: Principal = Depends(current), db: Session = Depends(get_db)):
    _may_view(p)
    used = _usage(db)
    return [_out(db, s, p, used=used) for s in db.scalars(select(Skill).order_by(Skill.name))]


@router.get("/builtin")
def builtin(p: Principal = Depends(current), db: Session = Depends(get_db)):
    _may_view(p)
    return {"source": sk.BUILTIN_SOURCE, "skills": _installed(db, sk.builtin_specs())}


@router.post("/builtin/{name}", status_code=201)
def install_builtin(name: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """Add a built-in skill, or update it to the library's text (a new version)."""
    p.require("skills", "edit")
    try:
        skill = sk.install_builtin(db, name, p.user_id)
    except sk.SkillError as exc:
        raise HTTPException(404, str(exc)) from exc
    db.commit()
    return _out(db, skill, p, detail=True)


@router.post("/import/preview")
async def import_preview(body: ImportIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """What a GitHub repository (or one folder of it) contains, before importing."""
    p.require("skills", "edit")
    try:
        owner, repo, ref, path = sk.parse_github(body.url)
        specs = sk.from_zip(await sk.fetch_github(owner, repo, ref), path)
    except sk.SkillError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"repository": f"{owner}/{repo}", "ref": ref, "path": path, "skills": _installed(db, specs)}


@router.post("/import", status_code=201)
async def import_github(body: ImportIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    p.require("skills", "edit")
    try:
        owner, repo, ref, path = sk.parse_github(body.url)
        specs = sk.from_zip(await sk.fetch_github(owner, repo, ref), path)
    except sk.SkillError as exc:
        raise HTTPException(400, str(exc)) from exc
    if body.names is not None:
        specs = [s for s in specs if s.name in set(body.names)]
        if not specs:
            raise HTTPException(400, "None of the chosen skills is in the repository")
    source = {"kind": "github", "url": f"https://github.com/{owner}/{repo}", "ref": ref}
    done = [sk.install(db, spec, source, p.user_id, body.language_note) for spec in specs]
    db.commit()
    return {"skills": [{**_out(db, s, p), "created": created} for s, created in done]}


@router.post("/upload", status_code=201)
async def upload(
    file: UploadFile, language_note: bool = True, p: Principal = Depends(current), db: Session = Depends(get_db)
):
    """A SKILL.md, or a .zip with one or more skill folders."""
    p.require("skills", "edit")
    data = await file.read()
    if len(data) > sk.MAX_ZIP:
        raise HTTPException(400, "The file is too large")
    name = (file.filename or "").lower()
    try:
        if name.endswith(".zip"):
            specs = sk.from_zip(data)
        else:
            fallback = name.removesuffix(".md").removesuffix("skill").strip("-_. ") or "skill"
            specs = [sk.spec_from_text(data.decode("utf-8", "replace"), fallback=fallback)]
    except sk.SkillError as exc:
        raise HTTPException(400, str(exc)) from exc
    source = {"kind": "upload", "file": file.filename or ""}
    done = [sk.install(db, spec, source, p.user_id, language_note) for spec in specs]
    db.commit()
    return {"skills": [{**_out(db, s, p), "created": created} for s, created in done]}


@router.get("/{skill_id}")
def get_skill(skill_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    _may_view(p)
    return _out(db, _skill(db, skill_id), p, detail=True)


def _apply(db: Session, s: Skill, body: SkillIn) -> None:
    name = body.name.strip().lower()
    if not sk.NAME.match(name):
        raise HTTPException(400, "The name is lowercase letters, digits and dashes (e.g. code-review)")
    clash = db.scalar(select(Skill).where(Skill.name == name))
    if clash is not None and clash.id != s.id:
        raise HTTPException(409, f"A skill named '{name}' already exists")
    files = {}
    for path, text in body.files.items():
        rel = path.strip().lstrip("./")
        if not rel or ".." in rel.split("/") or len(text.encode()) > sk.MAX_FILE:
            raise HTTPException(400, f"Invalid supporting file '{path}'")
        files[rel] = text
    if len(files) > sk.MAX_FILES:
        raise HTTPException(400, f"At most {sk.MAX_FILES} supporting files")
    meta = dict(s.meta or {})
    if body.user_invoked:
        meta["disable-model-invocation"] = True
    else:
        meta.pop("disable-model-invocation", None)
    changed = (s.name, s.description, s.body, s.files, s.meta) != (
        name,
        body.description.strip(),
        body.body,
        files,
        meta,
    )
    s.name, s.description, s.body, s.files, s.meta = name, body.description.strip(), body.body, files, meta
    s.enabled = body.enabled
    if changed and s.id is not None:
        s.version = (s.version or 1) + 1


@router.post("", status_code=201)
def create_skill(body: SkillIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    p.require("skills", "edit")
    s = Skill(created_by=p.user_id, version=1, source={"kind": "manual"}, meta={})
    _apply(db, s, body)
    db.add(s)
    db.commit()
    return _out(db, s, p, detail=True)


@router.put("/{skill_id}")
def update_skill(skill_id: str, body: SkillIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    p.require("skills", "edit")
    s = _skill(db, skill_id)
    _apply(db, s, body)
    db.commit()
    return _out(db, s, p, detail=True)


@router.delete("/{skill_id}", status_code=204)
def delete_skill(skill_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    """The skill goes; agents and rooms that had it simply no longer get it."""
    p.require("skills", "edit")
    s = _skill(db, skill_id)
    for a in db.scalars(select(Agent)):
        if s.id in (a.skills or []):
            a.skills = [x for x in a.skills if x != s.id]
    for r in db.scalars(select(Room)):
        cfg = r.config or {}
        if s.id in (cfg.get("skills") or []):
            r.config = {**cfg, "skills": [x for x in cfg["skills"] if x != s.id]}
    db.delete(s)
    db.commit()
