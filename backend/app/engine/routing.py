"""Per-agent model routing: an optional cheaper model for simple steps and a stronger fallback model.

- cheap: used for the steps that only process tool results. If it would give the final answer, that
  reply is dropped and the main model answers, so the final answer always comes from the main model.
- strong: replaces the main model for the rest of the agent's work once the task proves hard:
  N tool errors in a row, more than a share of the step limit used, or the critic rejected the answer.
"""

from dataclasses import dataclass, field
from typing import Any

from ..providers.base import ChatMessage

DEFAULT_STRONG = {"tool_errors": 2, "steps_ratio": 0.5, "on_review": True}


@dataclass
class ModelSlot:
    provider: str
    model: str
    params: dict[str, Any]
    api_key: str | None = None
    base_url: str | None = None

    @property
    def origin(self) -> str:
        return f"{self.provider}:{self.model}"


@dataclass
class Routing:
    cheap: ModelSlot | None = None
    strong: ModelSlot | None = None
    tool_errors: int = 2  # 0 = off
    steps_ratio: float = 0.5  # 0 = off
    on_review: bool = True
    notes: list[str] = field(default_factory=list)  # e.g. a missing API key for an extra model


def strong_triggers(cfg: dict[str, Any]) -> dict[str, Any]:
    out = dict(DEFAULT_STRONG)
    for key in DEFAULT_STRONG:
        if key in cfg and cfg[key] is not None:
            out[key] = cfg[key]
    out["tool_errors"] = max(0, int(out["tool_errors"]))
    out["steps_ratio"] = min(max(float(out["steps_ratio"]), 0.0), 1.0)
    out["on_review"] = bool(out["on_review"])
    return out


def _describe_calls(msg: ChatMessage) -> str:
    calls = "\n".join(f"- {c.name}({c.arguments})" for c in msg.tool_calls)
    parts = [p for p in (msg.text.strip(), f"[Tool calls]\n{calls}" if calls else "") if p]
    return "\n\n".join(parts) or "(no text)"


def adapt_history(messages: list[ChatMessage], origin: str) -> list[ChatMessage]:
    """Messages as `origin` may receive them: assistant turns of other models become plain text.

    Native payloads (Claude thinking blocks, Gemini signatures) and tool-use ids only make sense to the
    model that produced them, so a foreign tool round-trip is replayed as an assistant text plus a user
    text with the results.
    """
    out: list[ChatMessage] = []
    foreign_calls = False
    for m in messages:
        if m.role == "assistant" and m.origin and m.origin != origin:
            out.append(ChatMessage(role="assistant", text=_describe_calls(m), origin=m.origin))
            foreign_calls = bool(m.tool_calls)
        elif m.role == "tool" and foreign_calls:
            results = "\n\n".join(f"[{r.name}{' – error' if r.is_error else ''}]\n{r.content}" for r in m.tool_results)
            out.append(ChatMessage(role="user", text=f"[Tool results]\n{results}"))
            foreign_calls = False
        else:
            out.append(m)
            foreign_calls = False
    return out
