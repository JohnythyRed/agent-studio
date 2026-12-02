"""Agents work one after another; each gets the previous agent's output."""

from ...plugins import register_strategy
from ..agent_loop import run_agent
from .base import RoomPlan, Strategy, StrategyError, user_message


@register_strategy
class PipelineStrategy(Strategy):
    id = "pipeline"
    label = {"cs": "Pipeline (řetěz)", "en": "Pipeline"}
    description = {
        "cs": "Členové pracují postupně v daném pořadí, každý navazuje na výstup předchozího.",
        "en": "Members work in order, each building on the previous member's output.",
    }

    async def run(self, ctx, plan: RoomPlan, history, user_text):
        agents = plan.members or ([plan.lead] if plan.lead else [])
        if not agents:
            raise StrategyError("The room has no agents")
        output, author = "", None
        for i, agent in enumerate(agents):
            if i == 0:
                prompt = user_text
            else:
                prompt = (
                    f"Original request:\n{user_text}\n\n"
                    f"Output of the previous step ({agents[i - 1].name}):\n{output}\n\n"
                    "Do your part of the work and return the improved / continued result."
                )
            output = await run_agent(ctx, agent, [*history, user_message(ctx, prompt)], label=f"{i + 1}/{len(agents)}")
            author = agent.id
        return output, author
