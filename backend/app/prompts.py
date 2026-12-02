"""Prompt library: reusable pieces of system prompts, grouped by the kind of agents that may get them.

An agent has kinds (`Agent.prompt_categories`) and prompts (`Agent.prompts`); only prompts of its kinds (or
of a universal category) apply. The run always uses the prompt's current text (see compose()).
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Agent, PromptCategory, PromptSnippet


def allowed(db: Session, snippet: PromptSnippet, categories: list[str]) -> bool:
    if snippet.category_id in (categories or []):
        return True
    category = db.get(PromptCategory, snippet.category_id)
    return bool(category and category.universal)


def agent_snippets(db: Session, agent: Agent) -> list[PromptSnippet]:
    out = []
    for sid in agent.prompts or []:
        snippet = db.get(PromptSnippet, sid)
        if snippet is not None and allowed(db, snippet, agent.prompt_categories or []):
            out.append(snippet)
    return out


def compose(db: Session, agent: Agent) -> str:
    """The agent's own system prompt followed by its library prompts."""
    parts = [agent.system_prompt or ""]
    for snippet in agent_snippets(db, agent):
        if snippet.content.strip():
            parts.append(f"## {snippet.name}\n{snippet.content.strip()}")
    return "\n\n".join(p for p in parts if p.strip())


def used_by(db: Session, snippet_id: str) -> list[Agent]:
    return [a for a in db.scalars(select(Agent)) if snippet_id in (a.prompts or [])]
