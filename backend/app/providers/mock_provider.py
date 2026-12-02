"""Demo provider: scripted, free and offline. Lets you try the whole app without an API key."""

import asyncio
import json
import re
import uuid

from ..plugins import register_provider
from .base import (
    ChatMessage,
    ChatRequest,
    ChatResponse,
    Provider,
    StreamCallbacks,
    ToolCall,
    Usage,
)

# Arguments the demo uses when it decides to show off a tool call.
# Ordered by preference: tools that need approval come first so the demo shows that flow.
_DEMO_ARGS = {
    "write_file": lambda q: {"path": "demo-notes.md", "content": f"# Demo\n\n{q}\n"},
    "run_python": lambda q: {"code": "print(sum(range(10)))"},
    "web_search": lambda q: {"query": q[:80]},
    "kb_search": lambda q: {"query": q[:200]},
    "memory_save": lambda q: {"content": f"User asked: {q[:300]}", "tags": ["demo"]},
    "memory_search": lambda q: {"query": q[:200]},
    "list_files": lambda q: {"path": "."},
    "task_create": lambda q: {"title": "Navazující krok", "description": q[:300], "priority": "normal"},
    "ask_user": lambda q: {"question": "Upřesníš prosím zadání?", "options": ["Stručně", "Podrobně"]},
    "create_document": lambda q: {
        "path": "demo-report.docx",
        "title": "Demo",
        "content": f"# Demo report\n\n{q}\n\n| Položka | Hodnota |\n|---|---|\n| A | 1 |\n",
    },
    "create_spreadsheet": lambda q: {
        "path": "demo-table.xlsx",
        "sheets": [{"name": "Data", "rows": [["Položka", "Hodnota"], ["A", "1"], ["B", "2.5"]]}],
    },
    "records_save": lambda q: {"table": "demo", "items": [{"key": q[:80] or "demo", "status": "demo"}]},
    "records_find": lambda q: {},
}


def _args_from_schema(tool, text: str) -> dict:
    """Plausible arguments for any tool: fills the required fields by type."""
    props = tool.parameters.get("properties", {})
    defaults = {"string": text[:200], "integer": 1, "number": 1, "boolean": True, "array": [], "object": {}}
    return {k: defaults.get(props.get(k, {}).get("type"), text[:200]) for k in tool.parameters.get("required", [])}


def _czech(text: str) -> bool:
    return bool(re.search(r"[ěščřžýáíéůúťďň]", text.lower()))


@register_provider
class MockProvider(Provider):
    id = "mock"
    label = "Demo (offline, bez API klíče)"
    models = ["demo"]
    needs_api_key = False
    params = []

    async def test_connection(self, api_key: str | None, base_url: str | None) -> str:
        return "OK (demo)"

    async def chat(self, req: ChatRequest, cb: StreamCallbacks) -> ChatResponse:
        last = req.messages[-1] if req.messages else ChatMessage(role="user", text="")
        user_text = next((m.text for m in reversed(req.messages) if m.role == "user"), "")
        cz = _czech(user_text + req.system)
        tool_names = {t.name: t for t in req.tools}
        calls: list[ToolCall] = []
        text = ""

        # A new request (not tool results replayed as text after a model switch, see engine/routing.py).
        fresh = last.role == "user" and not last.text.startswith("[Tool results]")
        review = re.search(r"<review_round>(\d+)</review_round>", last.text) if last.role == "user" else None
        schema_match = re.search(r"<output_(?:schema|format)>.*?(\{.*\})\s*</output_", user_text, re.S)
        if schema_match and last.role == "user" and not review:
            # Demo answer in the room's required JSON format.
            from ..engine.output import example_value

            text = json.dumps(example_value(json.loads(schema_match.group(1))), ensure_ascii=False)
        elif "<eval_judge>" in req.system:
            # Demo judge: an answer that is not empty passes.
            ok = "<answer>\n\n</answer>" not in user_text
            text = json.dumps({"pass": ok, "score": 8 if ok else 2, "feedback": "Demo hodnocení."}, ensure_ascii=False)
        elif "<critic_brief>" in req.system:
            brief = re.sub(r"</?brief>", "", user_text).strip()[:200]
            text = json.dumps(
                {
                    "name": "Kritik" if cz else "Critic",
                    "description": ("Kontroluje: " if cz else "Reviews: ") + brief,
                    "system_prompt": ("Jsi přísný kontrolor výstupů pro zadání: " if cz else "You strictly review: ")
                    + brief,
                    "criteria": ["Odpověď splňuje zadání" if cz else "The answer fulfils the brief"],
                },
                ensure_ascii=False,
            )
        elif review:
            # Demo critic: rejects the first version, accepts the revision.
            passed = int(review.group(1)) >= 2
            feedback = "Doplň konkrétní příklady a shrnutí." if cz else "Add concrete examples and a summary."
            text = json.dumps({"pass": passed, "score": 8 if passed else 5, "feedback": feedback}, ensure_ascii=False)
        elif fresh and "delegate" in tool_names:
            members = tool_names["delegate"].parameters["properties"]["agent"].get("enum", [])
            text = "Rozdělím úkol mezi tým." if cz else "I'll split the task across the team."
            calls = [
                ToolCall(id=f"mock_{uuid.uuid4().hex[:8]}", name="delegate", arguments={"agent": m, "task": user_text})
                for m in members
            ]
        elif fresh and "delegate_to_room" in tool_names:
            room = tool_names["delegate_to_room"].parameters["properties"]["room"]["enum"][0]
            text = f"Předám úkol pokoji {room}." if cz else f"I'll hand the task to the {room} room."
            calls = [
                ToolCall(
                    id=f"mock_{uuid.uuid4().hex[:8]}",
                    name="delegate_to_room",
                    arguments={"room": room, "task": user_text},
                )
            ]
        elif fresh and (usable := [n for n in _DEMO_ARGS if n in tool_names]):
            name = usable[0]
            text = f"Použiji nástroj {name}." if cz else f"Let me use the {name} tool."
            calls = [ToolCall(id=f"mock_{uuid.uuid4().hex[:8]}", name=name, arguments=_DEMO_ARGS[name](user_text))]
        elif fresh and (mcp := [t for n, t in tool_names.items() if n.startswith(("mcp_", "api_", "db_"))]):
            tool = mcp[0]
            text = f"Použiji MCP nástroj {tool.name}." if cz else f"Let me use the MCP tool {tool.name}."
            calls = [
                ToolCall(
                    id=f"mock_{uuid.uuid4().hex[:8]}", name=tool.name, arguments=_args_from_schema(tool, user_text)
                )
            ]
        elif last.role == "tool" or last.text.startswith("[Tool results]"):
            # (a model switch replays tool results as text – see engine/routing.py)
            results = "\n".join(f"- {r.name}: {r.content[:300]}" for r in last.tool_results) or last.text[:600]
            text = (
                f"Hotovo. Výsledky nástrojů:\n{results}\n\n(Toto je demo odpověď – připoj API klíč pro skutečný model.)"
                if cz
                else f"Done. Tool results:\n{results}\n\n(This is a demo answer – add an API key for a real model.)"
            )
        else:
            role = req.system.splitlines()[0][:120] if req.system else ""
            text = (
                f"[Demo] {role}\n\nK úkolu „{user_text[:200]}“ bych postupoval takto: 1) ujasnit cíl, "
                "2) navrhnout řešení, 3) ověřit výsledek."
                if cz
                else f"[Demo] {role}\n\nFor the task “{user_text[:200]}” I would: 1) clarify the goal, "
                "2) propose a solution, 3) verify the result."
            )

        seen = [a for m in req.messages for a in m.attachments]
        if seen and last.role == "user":
            names = ", ".join(f"{a.name} ({a.kind})" for a in seen)
            text = (f"Vidím přílohy: {names}.\n\n" if cz else f"I can see the attachments: {names}.\n\n") + text

        if cb.on_thinking:
            await cb.on_thinking("Přemýšlím…" if cz else "Thinking…")
        for word in re.findall(r"\S+\s*", text):
            if cb.on_text:
                await cb.on_text(word)
            await asyncio.sleep(0.015)

        prompt_chars = len(req.system) + sum(
            len(m.text) + len(json.dumps([r.content for r in m.tool_results])) for m in req.messages
        )
        return ChatResponse(
            message=ChatMessage(role="assistant", text=text, tool_calls=calls),
            usage=Usage(input_tokens=prompt_chars // 4 + 50, output_tokens=len(text) // 4 + 5),
            stop_reason="tool_use" if calls else "end",
            model=req.model or "demo",
        )
