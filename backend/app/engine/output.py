"""Structured output: a room can require its final answer as JSON matching a JSON schema.

Config: room.config.output = {"schema": {...JSON schema...}}. The agents are told the format up front;
if the final answer still is not valid, the room's manager (without tools) converts it, up to twice.
The parsed value is stored on Run.output and sent with webhooks.
"""

import json
import re
from dataclasses import replace
from typing import Any

import jsonschema

from ..providers.base import ChatMessage
from .agent_loop import run_agent
from .context import AgentRuntime, RunContext
from .routing import Routing

ATTEMPTS = 2

FORMAT_NOTE = """

<output_format>
Your final answer must be a single JSON value matching this JSON schema (no text around it):
{schema}
</output_format>"""

CONVERT_PROMPT = """Convert the answer below into JSON that matches the schema exactly. Reply with the JSON only.

<output_schema>
{schema}
</output_schema>

<answer>
{answer}
</answer>{problems}"""


def output_schema(options: dict[str, Any]) -> dict[str, Any] | None:
    cfg = options.get("output") or {}
    schema = cfg.get("schema")
    return schema if isinstance(schema, dict) and schema else None


def check_schema(schema: Any) -> None:
    """Raises ValueError for an invalid JSON schema (used when the room is saved)."""
    if not isinstance(schema, dict):
        raise ValueError("The output schema must be a JSON object")
    try:
        jsonschema.Draft202012Validator.check_schema(schema)
    except jsonschema.SchemaError as exc:
        raise ValueError(f"Invalid JSON schema: {exc.message}") from exc


def extract_json(text: str) -> Any:
    """The JSON value in a reply: the whole text, a ```json fence, or the first parseable {...}/[...]."""
    text = text.strip()
    candidates = [text]
    candidates += [m.group(1) for m in re.finditer(r"```(?:json)?\s*(.*?)```", text, re.S)]
    for candidate in candidates:
        try:
            return json.loads(candidate)
        except ValueError:
            pass
    decoder = json.JSONDecoder()
    for m in re.finditer(r"[\[{]", text):
        try:
            value, _ = decoder.raw_decode(text[m.start() :])
            return value
        except ValueError:
            continue
    raise ValueError("No JSON found in the answer")


def validate(schema: dict[str, Any], value: Any) -> list[str]:
    validator = jsonschema.Draft202012Validator(schema)
    return [f"{'/'.join(map(str, e.path)) or '(root)'}: {e.message}" for e in validator.iter_errors(value)][:20]


def parse(schema: dict[str, Any], text: str) -> tuple[Any, list[str]]:
    try:
        value = extract_json(text)
    except ValueError as exc:
        return None, [str(exc)]
    return value, validate(schema, value)


async def enforce(ctx: RunContext, formatter: AgentRuntime | None, schema: dict[str, Any], answer: str):
    """(answer text, structured value or None)."""
    value, problems = parse(schema, answer)
    if not problems:
        return json.dumps(value, ensure_ascii=False, indent=2), value
    if formatter is not None:
        # The manager, without tools or model routing, just reformats.
        plain = replace(formatter, tools=[], routing=Routing(), max_steps=1)
        schema_text = json.dumps(schema, ensure_ascii=False, indent=2)
        for _ in range(ATTEMPTS):
            note = "\n\nProblems of the previous attempt:\n" + "\n".join(f"- {p}" for p in problems)
            prompt = CONVERT_PROMPT.format(schema=schema_text, answer=answer, problems=note)
            reply = await run_agent(ctx, plain, [ChatMessage(role="user", text=prompt)], label="output")
            value, problems = parse(schema, reply)
            if not problems:
                return json.dumps(value, ensure_ascii=False, indent=2), value
    await ctx.emit(
        "notice",
        level="warning",
        kind="output_invalid",
        text="The answer does not match the room's output schema: " + "; ".join(problems[:5]),
    )
    return answer, None


def example_value(schema: dict[str, Any]) -> Any:
    """A plausible value for a schema (the offline demo model uses it)."""
    if "enum" in schema:
        return schema["enum"][0]
    if "const" in schema:
        return schema["const"]
    kind = schema.get("type")
    if isinstance(kind, list):
        kind = next((k for k in kind if k != "null"), "string")
    if kind == "object" or "properties" in schema:
        props = schema.get("properties", {})
        return {k: example_value(v) for k, v in props.items()}
    if kind == "array":
        return [example_value(schema.get("items") or {"type": "string"})] * max(1, schema.get("minItems", 1))
    if kind == "integer":
        return int(schema.get("minimum", 1))
    if kind == "number":
        return float(schema.get("minimum", 1))
    if kind == "boolean":
        return True
    return "demo"
