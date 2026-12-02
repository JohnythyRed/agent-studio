"""A lead agent plans and delegates sub-tasks to team members through a tool."""

from typing import Any

from ...plugins import register_strategy
from ...providers.base import ChatMessage
from ...tools.base import Tool, ToolContext, ToolError
from ..agent_loop import run_agent
from ..context import AgentRuntime, RunContext
from .base import RoomPlan, Strategy, StrategyError, roster, user_message


class DelegateTool(Tool):
    name = "delegate"
    label = {"cs": "Delegovat", "en": "Delegate"}

    def __init__(self, ctx: RunContext, members: list[AgentRuntime]):
        self.ctx = ctx
        self.by_name = {m.name: m for m in members}
        self.description = (
            "Hand a self-contained sub-task to a team member and get their answer back. "
            "Several delegate calls in one turn run in parallel. The member does not see "
            "the conversation, so include all context they need in `task`."
        )
        self.parameters = {
            "type": "object",
            "properties": {
                "agent": {"type": "string", "enum": list(self.by_name)},
                "task": {"type": "string", "description": "Complete instructions for the member"},
            },
            "required": ["agent", "task"],
        }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        member = self.by_name.get(args["agent"])
        if member is None:
            raise ToolError(f"No team member named '{args['agent']}'")
        return (
            await run_agent(
                self.ctx,
                member,
                [ChatMessage(role="user", text=args["task"])],
                parent_span=ctx.span,
                label=f"← {ctx.agent_name}",
            )
            or "(no answer)"
        )


@register_strategy
class ManagerStrategy(Strategy):
    id = "manager"
    uses_lead = True
    label = {"cs": "Manažer + tým", "en": "Manager + team"}
    description = {
        "cs": "Hlavní agent rozdělí práci, deleguje ji členům (i paralelně) a složí výsledek.",
        "en": "The lead splits the work, delegates it to members (in parallel too) and combines the result.",
    }

    async def run(self, ctx, plan: RoomPlan, history, user_text):
        if plan.lead is None:
            raise StrategyError("The manager strategy needs a lead agent")
        if not plan.members:
            # A fresh room has only its manager: it simply does the work itself.
            answer = await run_agent(ctx, plan.lead, [*history, user_message(ctx, user_text)])
            return answer, plan.lead.id
        suffix = (
            "You lead a team of agents. Delegate sub-tasks with the `delegate` tool when a "
            "member is better suited or work can run in parallel; do simple things yourself. "
            "When you have what you need, give the user the final answer.\n\nTeam:\n" + roster(plan.members)
        )
        answer = await run_agent(
            ctx,
            plan.lead,
            [*history, user_message(ctx, user_text)],
            extra_tools=[DelegateTool(ctx, plan.members)],
            system_suffix=suffix,
        )
        return answer, plan.lead.id
