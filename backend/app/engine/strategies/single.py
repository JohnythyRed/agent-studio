from ...plugins import register_strategy
from ..agent_loop import run_agent
from .base import RoomPlan, Strategy, StrategyError, user_message


@register_strategy
class SingleStrategy(Strategy):
    id = "single"
    uses_lead = True
    label = {"cs": "Jeden agent", "en": "Single agent"}
    description = {
        "cs": "Odpovídá hlavní agent (nebo první člen) se svými nástroji.",
        "en": "The lead agent (or the first member) answers using its tools.",
    }

    async def run(self, ctx, plan: RoomPlan, history, user_text):
        agent = plan.lead or (plan.members[0] if plan.members else None)
        if agent is None:
            raise StrategyError("The room has no agents")
        answer = await run_agent(ctx, agent, [*history, user_message(ctx, user_text)])
        return answer, agent.id
