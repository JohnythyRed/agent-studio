"""Talking to the user during a run."""

from typing import Any

from ..plugins import register_tool
from .base import Tool, ToolContext, ToolError


@register_tool
class AskUser(Tool):
    name = "ask_user"
    description = (
        "Ask the user a question and wait for the answer – to clarify an ambiguous task, choose between "
        "options or confirm assumptions before doing expensive work. Ask one focused question at a time; "
        "offer short options when the possible answers are known. Do not ask what you can find out yourself."
    )
    label = {"cs": "Otázka na uživatele", "en": "Ask the user"}
    parameters = {
        "type": "object",
        "properties": {
            "question": {"type": "string"},
            "options": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Optional suggested answers; the user can still answer freely",
            },
        },
        "required": ["question"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> str:
        question = (args.get("question") or "").strip()
        if not question:
            raise ToolError("The question is empty.")
        if ctx.ask is None:
            return "No user is available right now. Continue with your best assumptions and state them."
        options = [str(o) for o in args.get("options") or []][:8]
        answer = (await ctx.ask(question, options)).strip()
        return f"The user answered: {answer}" if answer else "The user gave no answer; use your best judgement."
