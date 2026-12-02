"""Skills: instructions in the SKILL.md format (front matter `name` + `description`, a Markdown body, optional
supporting files next to it) that an agent loads only when a task needs them.

An agent sees just the names and descriptions of its skills (its own plus the room's, `room.config.skills`) in its
system prompt and gets the `use_skill` tool, which returns a skill's full text or one of its supporting files.
Skills come from the built-in library (`skills_builtin/`), a GitHub repository, an uploaded SKILL.md or .zip, or are
written by hand. Nothing in a skill is executed: scripts next to it are only text the agent may read.
"""

import io
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Agent, Room, Skill
from .tools.base import Tool, ToolContext, ToolError

NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
BUILTIN_DIR = Path(__file__).parent / "skills_builtin"
TEXT_SUFFIXES = {".md", ".txt", ".sh", ".py", ".js", ".ts", ".json", ".yaml", ".yml", ".csv", ".html", ".toml"}
MAX_FILE = 200_000  # bytes per supporting file
MAX_FILES = 50
MAX_TOTAL = 1_000_000  # all supporting files of one skill
MAX_BODY = 100_000
MAX_ZIP = 30_000_000
# Added to imported skills when asked (and written into the built-in ones): answer in the user's language.
LANGUAGE_NOTE = (
    "Language: always talk to the user in the language they write in (e.g. Czech), even though this skill is "
    "written in English. Keep code, identifiers and file names as they are."
)
# Tests replace this with an httpx.MockTransport.
TRANSPORT: httpx.AsyncBaseTransport | None = None


class SkillError(ValueError):
    pass


@dataclass
class SkillSpec:
    name: str
    description: str
    body: str
    files: dict[str, str] = field(default_factory=dict)
    meta: dict[str, Any] = field(default_factory=dict)
    path: str = ""  # folder of the SKILL.md inside its source

    def summary(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "path": self.path,
            "files": sorted(self.files),
            "user_invoked": bool(self.meta.get("disable-model-invocation")),
        }


# --- parsing --------------------------------------------------------------------------------------


def _scalar(value: str) -> Any:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    if value.lower() in ("true", "false"):
        return value.lower() == "true"
    return value


def parse_skill_md(text: str) -> tuple[dict[str, Any], str]:
    """(front matter, body). The front matter is the usual simple `key: value` YAML of SKILL.md files."""
    text = text.lstrip("﻿")
    if not text.startswith("---"):
        return {}, text.strip()
    lines = text.splitlines()
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end is None:
        raise SkillError("The front matter of SKILL.md is not closed with ---")
    meta: dict[str, Any] = {}
    key = None
    for line in lines[1:end]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = re.match(r"^([A-Za-z0-9_-]+):\s*(.*)$", line)
        if m and not line.startswith((" ", "\t")):
            key, value = m.group(1), m.group(2)
            meta[key] = "" if value.strip() in (">", "|", ">-", "|-") else _scalar(value)
        elif key is not None and isinstance(meta.get(key), str):  # folded / continued value
            meta[key] = (meta[key] + " " + line.strip()).strip()
    return meta, "\n".join(lines[end + 1 :]).strip()


def spec_from_text(text: str, files: dict[str, str] | None = None, path: str = "", fallback: str = "") -> SkillSpec:
    meta, body = parse_skill_md(text)
    name = str(meta.pop("name", "") or fallback).strip().lower()
    if not NAME.match(name):
        raise SkillError(f"'{name}' is not a valid skill name (lowercase letters, digits and dashes)")
    description = str(meta.pop("description", "") or "").strip()
    if not description:
        raise SkillError(f"The skill '{name}' has no description")
    if not body:
        raise SkillError(f"The skill '{name}' has no instructions")
    if len(body) > MAX_BODY:
        raise SkillError(f"The skill '{name}' is too long")
    return SkillSpec(name, description[:1000], body, files or {}, meta, path)


def _keep(rel: str, size: int) -> bool:
    return (
        PurePosixPath(rel).suffix.lower() in TEXT_SUFFIXES
        and size <= MAX_FILE
        and not any(part.startswith(".") for part in PurePosixPath(rel).parts)
    )


def _add_file(files: dict[str, str], rel: str, data: bytes) -> None:
    if len(files) >= MAX_FILES or sum(len(v) for v in files.values()) + len(data) > MAX_TOTAL:
        return
    try:
        files[rel] = data.decode("utf-8")
    except UnicodeDecodeError:
        pass  # binary: skipped


def from_dir(root: Path) -> list[SkillSpec]:
    """Every folder under `root` that holds a SKILL.md."""
    out = []
    for md in sorted(root.rglob("SKILL.md")):
        folder = md.parent
        files: dict[str, str] = {}
        for f in sorted(folder.rglob("*")):
            rel = f.relative_to(folder).as_posix()
            if f.is_file() and f.name != "SKILL.md" and _keep(rel, f.stat().st_size):
                _add_file(files, rel, f.read_bytes())
        out.append(
            spec_from_text(md.read_text(encoding="utf-8"), files, folder.relative_to(root).as_posix(), folder.name)
        )
    return out


def from_zip(data: bytes, subpath: str = "") -> list[SkillSpec]:
    """Skills in a .zip (a GitHub archive has one top folder, which is skipped), optionally only under `subpath`."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise SkillError("Not a valid .zip file") from exc
    entries = [i for i in archive.infolist() if not i.is_dir()]
    tops = {i.filename.split("/", 1)[0] for i in entries}
    strip = next(iter(tops)) + "/" if len(tops) == 1 and all("/" in i.filename for i in entries) else ""
    names = {i.filename[len(strip) :]: i for i in entries if i.filename.startswith(strip)}
    prefix = subpath.strip("/")
    out = []
    for rel, info in sorted(names.items()):
        if PurePosixPath(rel).name != "SKILL.md" or (prefix and not (rel + "/").startswith(prefix + "/")):
            continue
        if info.file_size > MAX_BODY * 2:
            raise SkillError(f"{rel} is too large")
        folder = str(PurePosixPath(rel).parent)
        folder = "" if folder == "." else folder
        files: dict[str, str] = {}
        for other, oinfo in names.items():
            if other == rel or not other.startswith(folder + "/" if folder else ""):
                continue
            sub = other[len(folder) + 1 :] if folder else other
            if _keep(sub, oinfo.file_size):
                _add_file(files, sub, archive.read(oinfo))
        fallback = PurePosixPath(folder).name or "skill"
        out.append(spec_from_text(archive.read(info).decode("utf-8", "replace"), files, folder, fallback))
    if not out:
        raise SkillError("No SKILL.md found" + (f" under {prefix}" if prefix else ""))
    return out


# --- GitHub ---------------------------------------------------------------------------------------

GITHUB_URL = re.compile(
    r"^(?:https?://github\.com/)?(?P<owner>[A-Za-z0-9_.-]+)/(?P<repo>[A-Za-z0-9_.-]+?)(?:\.git)?"
    r"(?:/(?:tree|blob)/(?P<ref>[^/]+)(?:/(?P<path>.*))?)?/?$"
)


def parse_github(url: str) -> tuple[str, str, str, str]:
    """(owner, repo, ref, path) from "owner/repo" or a github.com URL (…/tree/<branch>/<folder>)."""
    m = GITHUB_URL.match(url.strip())
    if not m:
        raise SkillError("Use a GitHub repository: owner/repo or https://github.com/owner/repo[/tree/branch/folder]")
    path = (m.group("path") or "").strip("/")
    if path.endswith("SKILL.md"):
        path = str(PurePosixPath(path).parent)
    return m.group("owner"), m.group("repo"), m.group("ref") or "HEAD", "" if path == "." else path


async def fetch_github(owner: str, repo: str, ref: str) -> bytes:
    """The repository as a .zip (public repositories; the host is always GitHub's)."""
    url = f"https://github.com/{owner}/{repo}/archive/{ref}.zip"
    kwargs: dict[str, Any] = {"timeout": 60, "follow_redirects": False}
    if TRANSPORT is not None:
        kwargs["transport"] = TRANSPORT
    async with httpx.AsyncClient(**kwargs) as client:
        for _ in range(3):  # github.com → codeload.github.com
            async with client.stream("GET", url) as resp:
                if resp.status_code in (301, 302, 303, 307, 308):
                    url = resp.headers.get("location", "")
                    if httpx.URL(url).host not in ("github.com", "codeload.github.com"):
                        raise SkillError("GitHub redirected somewhere unexpected")
                    continue
                if resp.status_code == 404:
                    raise SkillError("Repository or branch not found (only public repositories can be imported)")
                if resp.status_code != 200:
                    raise SkillError(f"GitHub answered HTTP {resp.status_code}")
                data = bytearray()
                async for chunk in resp.aiter_bytes():
                    data.extend(chunk)
                    if len(data) > MAX_ZIP:
                        raise SkillError("The repository is too large to import")
                return bytes(data)
    raise SkillError("Too many redirects from GitHub")


# --- library --------------------------------------------------------------------------------------


def builtin_specs() -> list[SkillSpec]:
    return from_dir(BUILTIN_DIR) if BUILTIN_DIR.is_dir() else []


BUILTIN_SOURCE = {
    "kind": "builtin",
    "author": "Matt Pocock",
    "license": "MIT",
    "url": "https://github.com/mattpocock/skills",
}


def with_language_note(body: str) -> str:
    return body if LANGUAGE_NOTE in body else f"{body.rstrip()}\n\n{LANGUAGE_NOTE}\n"


def install(
    db: Session, spec: SkillSpec, source: dict[str, Any], user_id: str | None, language_note: bool = False
) -> tuple[Skill, bool]:
    """Creates the skill, or updates the one of the same name (a new version). Returns (skill, created)."""
    body = with_language_note(spec.body) if language_note else spec.body
    skill = db.scalar(select(Skill).where(Skill.name == spec.name))
    created = skill is None
    if created:
        skill = Skill(name=spec.name, created_by=user_id, version=1, enabled=True)
        db.add(skill)
    elif (skill.description, skill.body, skill.files, skill.meta) == (spec.description, body, spec.files, spec.meta):
        skill.source = {**source, "path": spec.path}
        return skill, False
    else:
        skill.version = (skill.version or 1) + 1
    skill.description, skill.body, skill.files, skill.meta = spec.description, body, spec.files, spec.meta
    skill.source = {**source, "path": spec.path}
    db.flush()
    return skill, created


def install_builtin(db: Session, name: str, user_id: str | None) -> Skill:
    spec = next((s for s in builtin_specs() if s.name == name), None)
    if spec is None:
        raise SkillError(f"No built-in skill '{name}'")
    return install(db, spec, BUILTIN_SOURCE, user_id)[0]


def skills_for(db: Session, agent: Agent, room: Room | None) -> list[Skill]:
    """The agent's enabled skills: its own and its room's."""
    room = room or db.get(Room, agent.room_id)
    ids = list(dict.fromkeys([*(agent.skills or []), *(((room.config or {}).get("skills") or []) if room else [])]))
    rows = [db.get(Skill, sid) for sid in ids]
    return [s for s in rows if s is not None and s.enabled]


def prompt_section(skills: list[Skill]) -> str:
    if not skills:
        return ""
    lines = [
        "## Skills",
        "You have these skills. When a request matches a skill's description, call use_skill with its name first "
        'and follow its instructions. A user may also ask for one by name, e.g. "/' + skills[0].name + '".',
    ]
    for s in skills:
        note = " (only when the user asks for it)" if (s.meta or {}).get("disable-model-invocation") else ""
        lines.append(f"- {s.name}: {s.description}{note}")
    return "\n".join(lines)


class SkillTool(Tool):
    """use_skill, bound to one agent's skills when a run starts (not listed among the selectable tools)."""

    name = "use_skill"
    label = {"cs": "Skilly: načíst skill", "en": "Skills: load a skill"}

    def __init__(self, skills: list[Skill]) -> None:
        self._skills = {s.name: (s.body, dict(s.files or {})) for s in skills}
        names = ", ".join(sorted(self._skills))
        self.description = (
            "Load the full instructions of one of your skills (listed in your instructions), or one of its "
            f"supporting files. Your skills: {names}."
        )
        self.parameters = {
            "type": "object",
            "properties": {
                "name": {"type": "string", "enum": sorted(self._skills)},
                "file": {"type": "string", "description": "A supporting file of the skill (relative path)"},
            },
            "required": ["name"],
        }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        name = str(args.get("name") or "")
        if name not in self._skills:
            raise ToolError(f"Unknown skill '{name}'. Your skills: {', '.join(sorted(self._skills))}")
        body, files = self._skills[name]
        wanted = str(args.get("file") or "").strip().lstrip("./")
        if wanted:
            if wanted not in files:
                raise ToolError(f"The skill '{name}' has no file '{wanted}'. Files: {', '.join(sorted(files)) or '-'}")
            return files[wanted]
        out = f"# Skill: {name}\n\n{body}"
        if files:
            out += "\n\n---\nSupporting files (load one with use_skill name + file): " + ", ".join(sorted(files))
        return out
