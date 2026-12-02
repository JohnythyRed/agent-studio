"""Room teams: the manager every room starts with, default models and copying agents."""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import Agent, Credential, Room
from .names import unique_name
from .settings_store import get_setting

# Preferred model when a key for the provider exists; otherwise the free demo model.
DEFAULT_MODELS = [
    ("anthropic", "claude-opus-5-5"),
    ("openai", "gpt-6.1-sol"),
    ("gemini", "gemini-2.5-pro"),
]

MANAGER = {
    "cs": {
        "name": "Manažer",
        "description": "Vede tým, rozděluje práci a skládá výsledek",
        "prompt": (
            "Jsi manažer týmu. Rozlož úkol na jasné kroky, deleguj je nejvhodnějším členům týmu "
            "a nakonec sestav ucelenou, přehlednou odpověď. Jednoduché věci udělej sám. Odpovídej česky."
        ),
    },
    "en": {
        "name": "Manager",
        "description": "Leads the team, splits the work and combines the result",
        "prompt": (
            "You are the team manager. Break the task into clear steps, delegate them to the best-suited "
            "team members and finally assemble a coherent, well-structured answer. Do simple things yourself."
        ),
    },
}

COPY_FIELDS = (
    "name",
    "description",
    "system_prompt",
    "provider",
    "model",
    "credential_id",
    "params",
    "tools",
    "mcp",
    "connectors",
    "prompt_categories",
    "prompts",
    "skills",
    "routing",
    "max_steps",
    "color",
)


def default_model(db: Session, room_id: str | None = None) -> tuple[str, str]:
    """Best provider with a usable key: the room's own keys or the global ones."""
    scope = Credential.room_id.is_(None)
    if room_id:
        scope = scope | (Credential.room_id == room_id)
    providers = set(db.scalars(select(Credential.provider).where(scope)))
    for provider, model in DEFAULT_MODELS:
        if provider in providers:
            return provider, model
    return "mock", "demo"


def next_position(db: Session, room_id: str) -> int:
    current = db.scalar(select(func.max(Agent.position)).where(Agent.room_id == room_id))
    return 0 if current is None else current + 1


def create_manager(db: Session, room: Room) -> Agent:
    lang = get_setting(db, "language") if get_setting(db, "language") in MANAGER else "cs"
    text = MANAGER[lang]
    provider, model = default_model(db, room.id)
    manager = Agent(
        room_id=room.id,
        position=0,
        name=text["name"],
        description=text["description"],
        system_prompt=text["prompt"],
        provider=provider,
        model=model,
        params={},
        tools=[],
        mcp=[],
        max_steps=20,
        color="#6d5efc",
    )
    db.add(manager)
    db.flush()
    room.lead_agent_id = manager.id
    return manager


def copy_agent(db: Session, source: Agent, room: Room, name: str | None = None) -> Agent:
    """Independent copy in `room`, appended to the team (never as its manager)."""
    agent = Agent(room_id=room.id, position=next_position(db, room.id))
    for field in COPY_FIELDS:
        value = getattr(source, field)
        setattr(
            agent, field, list(value) if isinstance(value, list) else dict(value) if isinstance(value, dict) else value
        )
    if name:
        agent.name = name
    # A copy never clashes with an agent already in the room: "Name (2)".
    agent.name = unique_name(db, Agent.name, agent.name, Agent.room_id == room.id, limit=200)
    if agent.credential_id:
        cred = db.get(Credential, agent.credential_id)
        # A key of the source room stays there; the copy uses the target room's keys instead.
        if cred is None or cred.room_id not in (None, room.id):
            agent.credential_id = None
    agent.routing = {role: dict(spec) for role, spec in (source.routing or {}).items() if spec}
    for spec in agent.routing.values():
        cred = db.get(Credential, spec["credential_id"]) if spec.get("credential_id") else None
        if spec.get("credential_id") and (cred is None or cred.room_id not in (None, room.id)):
            spec["credential_id"] = None
    db.add(agent)
    db.flush()
    return agent
