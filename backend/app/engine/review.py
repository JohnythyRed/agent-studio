"""Quality loop: a critic agent of the room reviews the answer and the team revises it.

Room config: `review = {enabled, critic_agent_id, min_rounds, max_rounds}`. The critic is an ordinary
agent of the room (its system prompt holds the criteria), left out of the team while reviewing is on.
"""

import json
import re
from dataclasses import dataclass
from typing import Any

from ..providers.base import ChatMessage
from .agent_loop import run_agent
from .context import AgentRuntime, RunContext

MAX_ROUNDS_LIMIT = 10

VERDICT_INSTRUCTIONS = """You are the reviewer of the team's answer. Judge it strictly against your criteria.
You may use your tools to check facts or files. Finish with ONLY a JSON object, no other text after it:
{"pass": true|false, "score": 0-10, "feedback": "concrete, actionable list of what must change"}
"pass" is true only when the answer meets all criteria. Write the feedback in the language of the task."""

REVIEW_PROMPT = """<task>
{task}
</task>

<answer>
{answer}
</answer>

<review_round>{round}</review_round>
Review the answer to the task above and return your verdict as JSON."""

REVISE_PROMPT = """The reviewer ({critic}) checked your answer (round {round}, score {score}/10) and asks for changes:

{feedback}

Revise the answer accordingly. Reply with the complete improved answer, not just the changes."""

POLISH_PROMPT = """The reviewer ({critic}) accepted your answer (round {round}, score {score}/10), but at least \
{min_rounds} review rounds are required. Improve it further using this feedback:

{feedback}

Reply with the complete improved answer."""


@dataclass
class ReviewConfig:
    critic_id: str
    min_rounds: int
    max_rounds: int


def review_config(options: dict[str, Any]) -> ReviewConfig | None:
    cfg = options.get("review") or {}
    if not cfg.get("enabled") or not cfg.get("critic_agent_id"):
        return None
    max_rounds = max(1, min(int(cfg.get("max_rounds") or 3), MAX_ROUNDS_LIMIT))
    min_rounds = max(1, min(int(cfg.get("min_rounds") or 1), max_rounds))
    return ReviewConfig(cfg["critic_agent_id"], min_rounds, max_rounds)


def parse_verdict(text: str) -> dict[str, Any]:
    """The last JSON verdict in the critic's reply. Unreadable replies count as a rejection."""
    decoder = json.JSONDecoder()
    verdict = None
    for m in re.finditer(r"\{", text):
        try:
            data, _ = decoder.raw_decode(text[m.start() :])
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and "pass" in data:
            verdict = data
    if verdict is None:
        return {"passed": False, "score": None, "feedback": text.strip()[:4000]}
    score = verdict.get("score")
    return {
        "passed": verdict.get("pass") is True or str(verdict.get("pass")).lower() == "true",
        "score": float(score) if isinstance(score, int | float) else None,
        "feedback": str(verdict.get("feedback") or "").strip(),
    }


async def run_with_review(ctx: RunContext, critic: AgentRuntime, cfg: ReviewConfig, attempt, user_text: str):
    """`attempt(extra_history, prompt)` runs the team once; returns the final (answer, author)."""
    answer, author = await attempt([], user_text)
    # Conversation of the revisions: the original task (with its attachments), each answer and feedback.
    extra: list[ChatMessage] = []
    prompt_msg = ChatMessage(role="user", text=user_text, attachments=list(ctx.attachments))
    for round_ in range(1, cfg.max_rounds + 1):
        reply = await run_agent(
            ctx,
            critic,
            [ChatMessage(role="user", text=REVIEW_PROMPT.format(task=user_text, answer=answer, round=round_))],
            system_suffix=VERDICT_INSTRUCTIONS,
            label=f"review {round_}",
        )
        verdict = parse_verdict(reply)
        last = round_ == cfg.max_rounds
        accepted = verdict["passed"] and round_ >= cfg.min_rounds
        await ctx.emit(
            "review",
            critic,
            round=round_,
            min_rounds=cfg.min_rounds,
            max_rounds=cfg.max_rounds,
            accepted=accepted,
            final=accepted or last,
            **verdict,
        )
        if accepted:
            break
        if last:
            if not verdict["passed"]:
                await ctx.emit(
                    "notice",
                    level="warning",
                    text=f"The reviewer did not accept the answer after {cfg.max_rounds} round(s); "
                    "showing the last version.",
                )
            break
        score = "?" if verdict["score"] is None else f"{verdict['score']:g}"
        prompt = (POLISH_PROMPT if verdict["passed"] else REVISE_PROMPT).format(
            critic=critic.name,
            round=round_,
            score=score,
            feedback=verdict["feedback"] or "-",
            min_rounds=cfg.min_rounds,
        )
        if not verdict["passed"]:
            ctx.review_rejected = True  # agents with a stronger fallback model switch to it
        extra += [prompt_msg, ChatMessage(role="assistant", text=answer)]
        prompt_msg = ChatMessage(role="user", text=prompt)
        ctx.attachments = []  # already part of the first message in `extra`
        answer, author = await attempt(list(extra), prompt)
    return answer, author


# --- generating a critic from a task description -----------------------------------------

GENERATOR_SYSTEM = """You design reviewer agents for a multi-agent team. <critic_brief>
Given what the team will work on, write a strict but fair reviewer: concrete, checkable acceptance
criteria (correctness, completeness, format, tone, constraints from the brief), what counts as a
blocking problem, and how to score 0-10. Use the language of the brief for all fields.
Return ONLY JSON: {"name": "...", "description": "one line", "system_prompt": "...", "criteria": ["..."]}"""


async def generate_critic_spec(rt: AgentRuntime, brief: str, record) -> dict[str, Any]:
    """Ask the room's manager model for a critic definition. `record(model, usage)` books the cost."""
    from ..plugins import PROVIDERS
    from ..providers.base import ChatRequest, ProviderError, StreamCallbacks

    provider = PROVIDERS[rt.provider]
    params = dict(rt.params)
    params.pop("show_thinking", None)
    if "max_tokens" in params:
        params["max_tokens"] = min(int(params["max_tokens"] or 8000), 8000)
    resp = await provider.chat(
        ChatRequest(
            model=rt.model,
            system=GENERATOR_SYSTEM,
            messages=[ChatMessage(role="user", text=f"<brief>\n{brief}\n</brief>")],
            tools=[],
            params=params,
            api_key=rt.api_key,
            base_url=rt.base_url,
        ),
        StreamCallbacks(),
    )
    record(resp.model or rt.model, resp.usage)
    text = resp.message.text
    for start in [m.start() for m in re.finditer(r"\{", text)]:
        try:
            data, _ = json.JSONDecoder().raw_decode(text[start:])
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and data.get("system_prompt"):
            criteria = [str(c) for c in data.get("criteria") or [] if str(c).strip()]
            prompt = str(data["system_prompt"]).strip()
            if criteria and not all(c in prompt for c in criteria[:1]):
                prompt += "\n\n" + "\n".join(f"- {c}" for c in criteria)
            return {
                "name": str(data.get("name") or "Kritik")[:100],
                "description": str(data.get("description") or "")[:300],
                "system_prompt": prompt,
            }
    raise ProviderError("The model did not return a usable critic definition – try again.")
