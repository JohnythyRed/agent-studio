"""Token prices (USD per 1M tokens) used for cost tracking and limits.

Defaults are a starting point - providers change prices, so check them and
override in Settings → Pricing. Matching is by exact model id, then by the
longest matching prefix.
"""

from typing import Any

from .providers.base import Usage


def _claude(inp: float, out: float) -> dict[str, float]:
    # Prompt cache: reads at 0.1x input, 5-minute writes at 1.25x input.
    return {"input": inp, "output": out, "cache_read": inp * 0.1, "cache_write": inp * 1.25}


DEFAULT_PRICING: dict[str, dict[str, float]] = {
    "claude-fable-5-1": _claude(10, 50),
    "claude-fable-5": _claude(10, 50),
    "claude-opus-5-5": _claude(4, 20),
    "claude-opus-5": _claude(5, 25),
    "claude-opus-4-8": _claude(5, 25),
    "claude-opus-4-7": _claude(5, 25),
    "claude-opus-4-6": _claude(5, 25),
    "claude-sonnet-5-5": _claude(2, 10),
    "claude-sonnet-5": _claude(2, 10),
    "claude-sonnet-4-6": _claude(3, 15),
    "claude-haiku-5-5": _claude(0.10, 0.50),
    "claude-haiku-4-5": _claude(1, 5),
    # Verify OpenAI / Gemini prices on the providers' pricing pages.
    # GPT-6 (Nov 2026, short context ≤ 272K tokens; longer prompts cost more).
    "gpt-6-astra": {"input": 10.00, "output": 50.00, "cache_read": 1.00, "cache_write": 12.50},
    "gpt-6.1-sol": {"input": 2.00, "output": 10.00, "cache_read": 0.20},
    "gpt-6.1-terra": {"input": 1.00, "output": 5.00, "cache_read": 0.05},
    "gpt-6-luna": {"input": 0.10, "output": 0.50, "cache_read": 0.01},
    # Older models, kept for agents that still use them.
    "gpt-5-nano": {"input": 0.05, "output": 0.40, "cache_read": 0.005},
    "gpt-5-mini": {"input": 0.25, "output": 2.00, "cache_read": 0.025},
    "gpt-5": {"input": 1.25, "output": 10.00, "cache_read": 0.125},
    "gpt-4.1": {"input": 2.00, "output": 8.00, "cache_read": 0.50},
    "gemini-2.5-pro": {"input": 1.25, "output": 10.00, "cache_read": 0.31},
    "gemini-2.5-flash-lite": {"input": 0.10, "output": 0.40, "cache_read": 0.025},
    "gemini-2.5-flash": {"input": 0.30, "output": 2.50, "cache_read": 0.075},
    "demo": {"input": 0, "output": 0},
    # Embedding models (input only).
    "text-embedding-3-small": {"input": 0.02, "output": 0},
    "text-embedding-3-large": {"input": 0.13, "output": 0},
    "gemini-embedding-001": {"input": 0.15, "output": 0},
    "voyage-3.5-lite": {"input": 0.02, "output": 0},
    "voyage-3.5": {"input": 0.06, "output": 0},
    "voyage-3-large": {"input": 0.18, "output": 0},
    "voyage-multilingual-2": {"input": 0.12, "output": 0},
    "demo-embed": {"input": 0, "output": 0},
    # Usually run locally through Ollama – free.
    "bge-m3": {"input": 0, "output": 0},
    "nomic-embed-text": {"input": 0, "output": 0},
    "mxbai-embed-large": {"input": 0, "output": 0},
}


def price_for(model: str, overrides: dict[str, Any] | None = None) -> dict[str, float] | None:
    table = {**DEFAULT_PRICING, **(overrides or {})}
    if model in table:
        return table[model]
    matches = [k for k in table if model.startswith(k)]
    if not matches:
        return None
    return table[max(matches, key=len)]


def cost_of(model: str, usage: Usage, overrides: dict[str, Any] | None = None) -> float | None:
    """Cost in USD, or None when the model has no known price."""
    p = price_for(model, overrides)
    if p is None:
        return None
    inp = p.get("input", 0)
    return (
        usage.input_tokens * inp
        + usage.output_tokens * p.get("output", 0)
        + usage.cache_read_tokens * p.get("cache_read", inp)
        + usage.cache_write_tokens * p.get("cache_write", inp)
    ) / 1_000_000
