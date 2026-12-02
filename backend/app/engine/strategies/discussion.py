"""Members discuss the topic in rounds; the lead (or last member) writes the conclusion."""

from ...plugins import register_strategy
from ...providers.base import ChatMessage, ParamSpec
from ..agent_loop import run_agent
from .base import RoomPlan, Strategy, StrategyError, user_message


@register_strategy
class DiscussionStrategy(Strategy):
    id = "discussion"
    uses_lead = True
    label = {"cs": "Diskuse (kulatý stůl)", "en": "Discussion (round table)"}
    description = {
        "cs": "Členové se střídají v kolech a reagují na sebe; hlavní agent nakonec shrne závěr.",
        "en": "Members take turns in rounds and respond to each other; the lead summarises at the end.",
    }
    options = [ParamSpec("rounds", "number", 2, min=1, max=10)]

    async def run(self, ctx, plan: RoomPlan, history, user_text):
        if not plan.members:
            raise StrategyError("A discussion needs at least one member")
        rounds = int(ctx.options.get("rounds") or 2)
        transcript: list[str] = []
        for r in range(1, rounds + 1):
            for agent in plan.members:
                said = "\n\n".join(transcript) or "(nobody has spoken yet)"
                prompt = (
                    f"Topic:\n{user_text}\n\nDiscussion so far:\n{said}\n\n"
                    f"Round {r}/{rounds}. You are {agent.name}. Add your perspective concisely, "
                    "respond to the others, and do not repeat what was already said."
                )
                reply = await run_agent(ctx, agent, [*history, user_message(ctx, prompt)], label=f"{r}/{rounds}")
                transcript.append(f"[{agent.name}]: {reply}")
        closer = plan.lead or plan.members[-1]
        summary = await run_agent(
            ctx,
            closer,
            [
                *history,
                ChatMessage(
                    role="user",
                    text=f"Topic:\n{user_text}\n\nDiscussion:\n"
                    + "\n\n".join(transcript)
                    + "\n\nWrite the final conclusion for the user: the agreed answer, "
                    "open disagreements and next steps.",
                ),
            ],
            label="∑",
        )
        return summary, closer.id
