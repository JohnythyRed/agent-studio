"""Practice ("cvičná") buildings: a private sandbox for each person to click through with test data before the real
thing, and to come back to any time while their access lasts.

- One per account, created at the first entry with sample rooms, tasks, a knowledge base and prompts.
- Only the offline demo model (no API keys area), strict caps on what can be created, nothing server-level.
- No administration: the owner gets the "Cvičení" role (rooms, tasks, knowledge, prompts … – no users, roles,
  keys, settings, MCP, connectors, custom tools, backups). "View as role" switches between safe preset roles
  (never above "Cvičení"), so the person sees how the app looks for a reader or an operator.
- Access is granted to everyone by default for `days` (alpha setting) from the first entry; the alpha
  administrator shortens, extends, revokes or grants it again per account. Expired buildings are deleted.
"""

import json
import logging
import shutil
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select

from . import buildings
from .accounts import add_member
from .alpha_db import Account, AlphaSession, BuildingRow, TrainingAccess, get_alpha_setting, set_alpha_setting
from .alpha_db import record as alpha_record
from .config import get_settings
from .db import SessionLocal, reset_engine, run_migrations

log = logging.getLogger(__name__)

DEFAULT_DAYS = 14
LIMITS = {
    "max_users": 1,
    "max_rooms": 6,
    "max_agents": 20,
    "max_tasks": 60,
    "max_kbs": 3,
    "max_kb_docs": 20,
    "max_schedules": 3,
    # Only the free demo model runs: any paid model call would stop at once.
    "monthly_cost_usd": 0.01,
    "max_storage_mb": 50,
}
# Practice buildings stay offline: these tools are left out of every run there.
NETWORK_TOOLS = frozenset(
    {
        "web_search",
        "fetch_url",
        "browser_open",
        "browser_click",
        "browser_read",
        "browser_screenshot",
        "browser_type",
        "chat_post",
    }
)
TRAINEE_ROLE = "trainee"
# What "view as" may switch to: the practice role and the safe built-in ones below it.
VIEW_AS = (TRAINEE_ROLE, "operator", "reader")
TRAINEE_RULES = [
    {"area": "rooms", "scope": "all", "ids": [], "level": "edit"},
    {"area": "knowledge", "scope": "all", "ids": [], "level": "edit"},
    {"area": "templates", "scope": "all", "ids": [], "level": "edit"},
    {"area": "prompts", "scope": "all", "ids": [], "level": "edit"},
    {"area": "skills", "scope": "all", "ids": [], "level": "edit"},
    {"area": "usage", "scope": "all", "ids": [], "level": "view"},
    {"area": "audit", "scope": "all", "ids": [], "level": "view"},
]


class TrainingError(Exception):
    pass


# --- settings and access -------------------------------------------------------------------------------------


def settings() -> dict[str, Any]:
    raw = get_alpha_setting("training", {}) or {}
    return {"enabled": bool(raw.get("enabled", True)), "days": int(raw.get("days") or DEFAULT_DAYS)}


def set_settings(enabled: bool, days: int) -> dict[str, Any]:
    if not 1 <= days <= 365:
        raise TrainingError("Days must be 1–365")
    set_alpha_setting("training", {"enabled": enabled, "days": days})
    return settings()


def _aware(d: datetime | None) -> datetime | None:
    return d.replace(tzinfo=UTC) if d is not None and d.tzinfo is None else d


def status(account_id: str, now: datetime | None = None) -> dict[str, Any]:
    """What the account may do: enter (and until when), or why not."""
    now = now or datetime.now(UTC)
    cfg = settings()
    with AlphaSession() as db:
        row = db.get(TrainingAccess, account_id)
        state = row.status if row else ("granted" if cfg["enabled"] else "none")
        expires = _aware(row.expires_at) if row else None
        building = buildings.by_id(row.building_id) if row and row.building_id else None
        days = (row.days if row and row.days else None) or cfg["days"]
        first = _aware(row.first_login_at) if row else None
    if state == "granted" and expires is not None and expires <= now:
        state = "expired"
    return {
        "status": state,  # granted | revoked | expired | none
        "days": days,
        "first_login_at": first,
        "expires_at": expires,
        "building": {"id": building.id, "slug": building.slug, "prefix": building.prefix} if building else None,
    }


def _access(db, account_id: str) -> TrainingAccess:
    row = db.get(TrainingAccess, account_id)
    if row is None:
        row = TrainingAccess(account_id=account_id, status="granted" if settings()["enabled"] else "revoked")
        db.add(row)
        db.flush()
    return row


def enter(account: Account, now: datetime | None = None) -> buildings.Building:
    """The account's practice building, created (and its period started) at the first entry."""
    now = now or datetime.now(UTC)
    info = status(account.id, now)
    if info["status"] == "revoked" or info["status"] == "none":
        raise TrainingError("You have no access to a practice building – ask the administrator")
    if info["status"] == "expired":
        raise TrainingError("Your access to the practice building has ended – ask the administrator to extend it")
    with AlphaSession() as db:
        row = _access(db, account.id)
        if row.first_login_at is None:
            row.first_login_at = now
            row.expires_at = now + timedelta(days=row.days or settings()["days"])
        expires = _aware(row.expires_at)
        building = buildings.by_id(row.building_id) if row.building_id else None
        db.commit()
    if building is None:
        building = _create(account, expires)
        with AlphaSession() as db:
            _access(db, account.id).building_id = building.id
            db.commit()
        alpha_record("training:create", account, building.id, building.name)
    return building


def _create(account: Account, expires: datetime | None) -> buildings.Building:
    slug = f"cvicna-{buildings.slugify(account.username)[:30]}-{uuid.uuid4().hex[:4]}"
    with AlphaSession() as db:
        row = BuildingRow(
            slug=slug,
            name=f"Cvičná budova – {account.display_name or account.username}",
            description="Pískoviště s testovacími daty a demo modelem.",
            kind="training",
            trusted=False,
            owner_account_id=account.id,
            expires_at=expires,
            limits=dict(LIMITS),
            position=10_000,
        )
        db.add(row)
        db.flush()
        row.path = f"buildings/{row.id}"
        building_id = row.id
        db.commit()
    buildings.refresh()
    b = buildings.by_id(building_id)
    with buildings.use(b):
        run_migrations()
        _roles()
        add_member(account, TRAINEE_ROLE)
        seed(account)
    return b


def _roles() -> None:
    from .models import Role

    with SessionLocal() as db:
        if db.get(Role, TRAINEE_ROLE) is None:
            db.add(
                Role(
                    id=TRAINEE_ROLE,
                    name="Cvičení",
                    description="Vše pro práci s pokoji, úkoly a znalostmi – bez správy aplikace.",
                    is_admin=False,
                    builtin=True,
                    rules=TRAINEE_RULES,
                    limits={},
                )
            )
            db.commit()


def destroy(b: buildings.Building) -> None:
    """Deletes a building's data and record (never the main building, never outside the data root)."""
    if b.is_main:
        raise TrainingError("The main building cannot be deleted")
    with buildings.use(b):
        s = get_settings()
        reset_engine(s.database_url)
        data, workspaces = s.data_dir, s.workspaces_dir
    root = get_settings().data_root.resolve()
    for path in (data, workspaces):
        if root in path.resolve().parents:
            shutil.rmtree(path, ignore_errors=True)
    with AlphaSession() as db:
        row = db.get(BuildingRow, b.id)
        if row is not None:
            db.delete(row)
        for access in db.scalars(select(TrainingAccess).where(TrainingAccess.building_id == b.id)):
            access.building_id = None
        db.commit()
    buildings.refresh()


def reset(account: Account) -> buildings.Building:
    """Back to the sample data (the access period stays)."""
    from .engine.runner import manager

    with AlphaSession() as db:
        row = db.get(TrainingAccess, account.id)
        building = buildings.by_id(row.building_id) if row and row.building_id else None
    if building is not None:
        if any(getattr(ctx, "building_id", None) == building.id for ctx in manager.active.values()):
            raise TrainingError("Something is still running in the practice building")
        destroy(building)
    alpha_record("training:reset", account, building.id if building else "", account.username)
    return enter(account)


def view_as(user_id: str, role_id: str) -> None:
    """Switches the owner's role in their practice building (only among VIEW_AS)."""
    from .models import User

    b = buildings.current()
    if b.kind != "training" or b.owner_account_id != user_id:
        raise TrainingError("Only in your own practice building")
    if role_id not in VIEW_AS:
        raise TrainingError("Choose one of the practice roles")
    with SessionLocal() as db:
        user = db.get(User, user_id)
        user.role_id = role_id
        db.commit()


def manage(account_id: str, action: str, by: Account, days: int | None = None, expires_at: datetime | None = None):
    """Alpha: grant (again, a fresh period from the next entry), revoke, or set the end (shorten / extend)."""
    remove = None
    with AlphaSession() as db:
        if db.get(Account, account_id) is None:
            raise TrainingError("Account not found")
        row = _access(db, account_id)
        if action == "grant":
            row.status, row.first_login_at, row.expires_at = "granted", None, None
            row.days = days or row.days
            remove = row.building_id  # a fresh building next time
        elif action == "revoke":
            row.status = "revoked"
            remove = row.building_id
        elif action == "set":
            if expires_at is None:
                raise TrainingError("Give the new end")
            row.status = "granted"
            row.expires_at = _aware(expires_at)
            if row.first_login_at is None:
                row.days = max(1, (row.expires_at - datetime.now(UTC)).days)
        elif action == "days":
            if not days or not 1 <= days <= 365:
                raise TrainingError("Days must be 1–365")
            row.days = days
            if row.first_login_at is not None:
                row.expires_at = _aware(row.first_login_at) + timedelta(days=days)
        else:
            raise TrainingError("Unknown action")
        row.updated_by = by.id
        new_end, building_id = row.expires_at, row.building_id
        db.commit()
    if remove:
        b = buildings.by_id(remove)
        if b is not None:
            destroy(b)
    elif building_id:
        with AlphaSession() as db:
            brow = db.get(BuildingRow, building_id)
            if brow is not None:
                brow.expires_at = new_end
                db.commit()
        buildings.refresh()
    alpha_record(f"training:{action}", by, account_id, account_id, days=days, expires_at=str(expires_at or ""))


def overview() -> list[dict[str, Any]]:
    with AlphaSession() as db:
        accounts = db.scalars(select(Account).order_by(Account.username)).all()
        ids = [(a.id, a.username, a.display_name) for a in accounts]
    out = []
    for aid, username, name in ids:
        info = status(aid)
        out.append({"account_id": aid, "username": username, "display_name": name, **info})
    return out


def cleanup(now: datetime | None = None) -> int:
    """Deletes practice buildings whose access ended (called by the scheduler loop)."""
    now = now or datetime.now(UTC)
    gone = 0
    for b in buildings.all_buildings(include_archived=True):
        if b.kind == "training" and b.expires_at is not None and _aware(b.expires_at) <= now:
            try:
                destroy(b)
                gone += 1
            except Exception:
                log.exception("Cannot delete the expired practice building %s", b.slug)
    return gone


# --- sample data -----------------------------------------------------------------------------------------------


GUIDE = """# Příručka cvičné budovy

Agent Studio je místo, kde pracují týmy AI agentů. Každý **pokoj** má manažera a členy týmu.

## Jak zadat práci
1. Otevřete pokoj a napište zprávu – tým odpoví a uvidíte průběh jeho práce.
2. Když chce agent použít nástroj, který mění věci (např. zápis souboru), požádá vás o schválení.
3. Větší práci zadejte jako **úkol** na tabuli Úkoly; výsledek schválíte, nebo vrátíte s poznámkou.

## Znalosti
Znalostní báze dávají agentům podklady. Tento dokument je v bázi „Příručka“ – zeptejte se na něj agenta.

## Ceny
V cvičné budově běží jen demo model, nic se neplatí.
"""


def _tool_name(entry: Any) -> str:
    return entry if isinstance(entry, str) else str(entry.get("name") or "")


def seed(account: Account) -> None:
    """Sample rooms, a floor, tasks, a knowledge base with a document, prompts and variables."""
    from .knowledge.ingest import file_path
    from .models import Floor, KBDocument, KnowledgeBase, PromptSnippet, Task
    from .room_io import builtin_templates, import_room

    with SessionLocal() as db:
        floor = Floor(name="Cvičné patro", position=1)
        db.add(floor)
        db.flush()
        templates = {t["id"]: t for t in builtin_templates("cs")}
        rooms = []
        for tid in list(templates)[:2]:
            data = json.loads(json.dumps(templates[tid]["data"]))
            for agent in data.get("agents") or []:
                agent["tools"] = [
                    t
                    for t in agent.get("tools") or []
                    if (t if isinstance(t, str) else t.get("name")) not in NETWORK_TOOLS
                ]
            room, _warnings = import_room(db, data)
            room.floor_id = floor.id
            rooms.append(room)
        db.flush()
        kb = KnowledgeBase(name="Příručka", description="Jak pracovat v Agent Studiu", kind="documents")
        db.add(kb)
        db.flush()
        main = rooms[0]
        main.kb_ids = [kb.id]
        main.config = {
            **(main.config or {}),
            "variables": [{"name": "firma", "value": "Cvičná s.r.o.", "description": "Pro koho tým pracuje"}],
            "task_templates": [
                {
                    "id": "cviceni",
                    "name": "Krátký report",
                    "title": "Report: {{tema}}",
                    "body": "Připrav krátký report o {{tema}} pro {{firma}}.",
                    "priority": "normal",
                    "labels": ["cvičení"],
                    "needs_review": True,
                    "due_in_days": 3,
                    "fields": [{"key": "tema", "label": "Téma", "type": "text", "required": True}],
                }
            ],
        }
        for i, (title, desc) in enumerate(
            (
                ("Shrň příručku", "Přečti si znalostní bázi Příručka a shrň ji do pěti bodů."),
                ("Navrhni plán týdne", "Navrhni plán práce týmu na příští týden pro {{firma}}."),
                ("Napiš uvítací e-mail", "Napiš krátký uvítací e-mail pro nového kolegu."),
            )
        ):
            db.add(
                Task(
                    room_id=main.id,
                    title=title,
                    description=desc,
                    created_by=account.id,
                    position=i + 1,
                    labels=["cvičení"],
                    checklist=[],
                    depends_on=[],
                    due_history=[],
                )
            )
        db.add(
            PromptSnippet(
                category_id="general",
                name="Tón cvičné firmy",
                description="Ukázka sdíleného promptu",
                content="Piš stručně, vlídně a v bodech.",
                created_by=account.id,
            )
        )
        data = GUIDE.encode()
        doc = KBDocument(kb_id=kb.id, filename="prirucka.md", mime="text/markdown", size=len(data), sha256="seed")
        db.add(doc)
        db.flush()
        file_path(kb.id, doc.id, doc.filename).write_bytes(data)
        db.commit()


def queue_documents(b: buildings.Building) -> None:
    """Indexes the sample documents (call from the event loop, after the building was created)."""
    from .knowledge.ingest import ingest_manager
    from .models import KBDocument

    with buildings.use(b), SessionLocal() as db:
        for doc_id in db.scalars(select(KBDocument.id).where(KBDocument.status == "pending")):
            ingest_manager.enqueue(doc_id)
