"""Orchestration strategies decide how the agents of a room cooperate."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

from ...providers.base import ChatMessage, ParamSpec
from ..context import AgentRuntime, RunContext


@dataclass
class RoomPlan:
    lead: AgentRuntime | None
    members: list[AgentRuntime]  # ordered, without the lead (and without the critic)
    critic: AgentRuntime | None = None  # reviews the final answer when the quality loop is on


class StrategyError(Exception):
    pass


class Strategy(ABC):
    id: str
    label: dict[str, str]
    description: dict[str, str]
    options: list[ParamSpec] = []
    uses_lead: bool = False

    @abstractmethod
    async def run(
        self, ctx: RunContext, plan: RoomPlan, history: list[ChatMessage], user_text: str
    ) -> tuple[str, str | None]:
        """Return (final answer, id of the agent that wrote it)."""

    def describe(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "description": self.description,
            "options": [o.__dict__ for o in self.options],
            "uses_lead": self.uses_lead,
        }


def roster(agents: list[AgentRuntime]) -> str:
    return "\n".join(f"- {a.name}: {a.description or '(no description)'}" for a in agents)


def user_message(ctx: RunContext, text: str) -> ChatMessage:
    """The user's request as a message, carrying the files attached to it."""
    return ChatMessage(role="user", text=text, attachments=list(ctx.attachments))
