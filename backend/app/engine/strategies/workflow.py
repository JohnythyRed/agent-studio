"""Workflow: your own flow of steps drawn as a graph (room.config.workflow).

Nodes:
  start      – the request enters here (exactly one)
  agent      – an agent of the room works on a prompt built from a template
  condition  – picks the "true" or "false" branch (text contains / regex / an agent answers yes or no)
  approval   – waits for you: approve → "true" branch, reject (with a note) → "false" branch
  end        – the final answer (a template, by default the previous step's output)

Templates may use {{input}} (your request), {{prev}} (output of the incoming step(s)),
{{node:<id>}} (output of a given step) and {{feedback}} (your note from the last approval step).
Edges without a branch run in parallel when several leave one node; a node with several incoming
edges waits for all of them (join). The graph must be acyclic.
"""

import asyncio
import re
import uuid
from typing import Any

from ...plugins import register_strategy
from ...providers.base import ChatMessage
from ..agent_loop import run_agent
from .base import RoomPlan, Strategy, StrategyError, user_message

NODE_TYPES = ("start", "agent", "condition", "approval", "end")
MAX_NODES = 60
APPROVE_WORDS = ("approve", "schválit", "ano", "yes", "ok")


class WorkflowError(ValueError):
    pass


def validate(workflow: dict[str, Any], agent_ids: set[str]) -> dict[str, Any]:
    """Checks a workflow definition; returns it cleaned. Raises WorkflowError."""
    nodes = workflow.get("nodes") or []
    edges = workflow.get("edges") or []
    if not isinstance(nodes, list) or not isinstance(edges, list):
        raise WorkflowError("A workflow has 'nodes' and 'edges' lists")
    if len(nodes) > MAX_NODES:
        raise WorkflowError(f"At most {MAX_NODES} steps")
    by_id: dict[str, dict] = {}
    for n in nodes:
        nid, kind = str(n.get("id") or ""), n.get("type")
        if not nid or nid in by_id:
            raise WorkflowError("Every step needs a unique id")
        if kind not in NODE_TYPES:
            raise WorkflowError(f"Unknown step type '{kind}'")
        data = dict(n.get("data") or {})
        if kind == "agent" and data.get("agent_id") not in agent_ids:
            raise WorkflowError(f"Step '{data.get('label') or nid}' has no agent of this room")
        if kind == "condition":
            mode = data.get("mode", "contains")
            if mode not in ("contains", "regex", "agent"):
                raise WorkflowError(f"Unknown condition '{mode}'")
            if mode == "regex":
                try:
                    re.compile(str(data.get("value", "")))
                except re.error as exc:
                    raise WorkflowError(f"Invalid regular expression: {exc}") from exc
            if mode == "agent" and data.get("agent_id") not in agent_ids:
                raise WorkflowError(f"Condition '{data.get('label') or nid}' needs an agent of this room")
        by_id[nid] = {"id": nid, "type": kind, "data": data, "position": n.get("position") or {"x": 0, "y": 0}}
    starts = [n for n in by_id.values() if n["type"] == "start"]
    if len(starts) != 1:
        raise WorkflowError("A workflow needs exactly one start")
    if not any(n["type"] == "end" for n in by_id.values()):
        raise WorkflowError("A workflow needs at least one end")
    clean_edges = []
    for e in edges:
        src, dst = str(e.get("source") or ""), str(e.get("target") or "")
        if src not in by_id or dst not in by_id:
            raise WorkflowError("An edge points to a missing step")
        branch = e.get("branch") or e.get("sourceHandle") or None
        if by_id[src]["type"] in ("condition", "approval"):
            if branch not in ("true", "false"):
                raise WorkflowError(f"Edges from '{by_id[src]['data'].get('label') or src}' need a yes/no branch")
        else:
            branch = None
        if by_id[dst]["type"] == "start":
            raise WorkflowError("Nothing can lead into the start")
        clean_edges.append(
            {"id": str(e.get("id") or uuid.uuid4().hex[:8]), "source": src, "target": dst, "branch": branch}
        )
    _check_acyclic(by_id, clean_edges)
    return {"nodes": list(by_id.values()), "edges": clean_edges}


def _check_acyclic(nodes: dict[str, dict], edges: list[dict]) -> None:
    out: dict[str, list[str]] = {nid: [] for nid in nodes}
    for e in edges:
        out[e["source"]].append(e["target"])
    state: dict[str, int] = {}

    def visit(nid: str) -> None:
        state[nid] = 1
        for nxt in out[nid]:
            if state.get(nxt) == 1:
                raise WorkflowError("The workflow contains a loop – use the quality loop for repeating work")
            if nxt not in state:
                visit(nxt)
        state[nid] = 2

    for nid in nodes:
        if nid not in state:
            visit(nid)


def render(template: str, values: dict[str, str], prev: str, request: str, feedback: str) -> str:
    def node(m: re.Match) -> str:
        return values.get(m.group(1), "")

    text = re.sub(r"\{\{\s*node:([\w-]+)\s*\}\}", node, template)
    return (
        text.replace("{{input}}", request)
        .replace("{{ input }}", request)
        .replace("{{prev}}", prev)
        .replace("{{ prev }}", prev)
        .replace("{{feedback}}", feedback)
    )


@register_strategy
class WorkflowStrategy(Strategy):
    id = "workflow"
    uses_lead = True
    label = {"cs": "Workflow (vlastní postup)", "en": "Workflow (custom flow)"}
    description = {
        "cs": "Postup nakreslený v editoru workflow: kroky agentů, podmínky, paralelní větve a schválení.",
        "en": "A flow drawn in the workflow editor: agent steps, conditions, parallel branches and approvals.",
    }

    async def run(self, ctx, plan: RoomPlan, history, user_text):
        agents = {rt.id: rt for rt in [plan.lead, *plan.members] if rt}
        try:
            wf = validate(ctx.options.get("workflow") or {}, set(agents))
        except WorkflowError as exc:
            raise StrategyError(f"Workflow: {exc}") from exc
        nodes = {n["id"]: n for n in wf["nodes"]}
        incoming: dict[str, list[dict]] = {nid: [] for nid in nodes}
        outgoing: dict[str, list[dict]] = {nid: [] for nid in nodes}
        for e in wf["edges"]:
            incoming[e["target"]].append(e)
            outgoing[e["source"]].append(e)

        outputs: dict[str, str] = {}
        authors: dict[str, str | None] = {}
        edge_state: dict[str, str] = {}  # edge id -> "active" | "dead"
        done: set[str] = set()
        state = {"feedback": "", "final": None, "author": None}
        start = next(n for n in nodes.values() if n["type"] == "start")

        def finish(nid: str, output: str | None, chosen: str | None = None) -> None:
            done.add(nid)
            if output is not None:
                outputs[nid] = output
            for e in outgoing[nid]:
                alive = output is not None and (e["branch"] is None or e["branch"] == chosen)
                edge_state[e["id"]] = "active" if alive else "dead"

        finish(start["id"], user_text)
        last_author = plan.lead.id if plan.lead else None
        while True:
            ready = [
                nid
                for nid in nodes
                if nid not in done and incoming[nid] and all(e["id"] in edge_state for e in incoming[nid])
            ]
            if not ready:
                break
            dead = [nid for nid in ready if all(edge_state[e["id"]] == "dead" for e in incoming[nid])]
            for nid in dead:
                finish(nid, None)  # not reached: propagate
            live = [nid for nid in ready if nid not in dead]
            if not live:
                continue
            results = await asyncio.gather(
                *(
                    self._step(ctx, plan, agents, history, nodes[nid], incoming[nid], outputs, user_text, state)
                    for nid in live
                )
            )
            for nid, (output, chosen, author) in zip(live, results, strict=True):
                finish(nid, output, chosen)
                if author:
                    authors[nid], last_author = author, author
                if nodes[nid]["type"] == "end" and state["final"] is None:
                    state["final"], state["author"] = output, last_author
        if state["final"] is None:
            # No end was reached (e.g. every branch was rejected): the latest output is the answer.
            reached = [nid for nid in nodes if nid in outputs and nid != start["id"]]
            state["final"] = outputs[reached[-1]] if reached else ""
            state["author"] = last_author
        return state["final"], state["author"]

    async def _step(self, ctx, plan, agents, history, node, incoming, outputs, request, state):
        """(output, chosen branch, author id) of one node."""
        data = node["data"]
        prev = "\n\n".join(outputs[e["source"]] for e in incoming if e["source"] in outputs)
        label = data.get("label") or node["type"]
        if node["type"] == "agent":
            agent = agents[data["agent_id"]]
            template = data.get("prompt") or "{{prev}}"
            prompt = render(template, outputs, prev, request, state["feedback"])
            if "{{input}}" not in template and prev != request:
                prompt = f"Original request:\n{request}\n\n{prompt}"  # later steps keep the context
            text = await run_agent(ctx, agent, [*history, user_message(ctx, prompt)], label=label)
            return text, None, agent.id
        if node["type"] == "condition":
            return prev, await self._condition(ctx, agents, data, prev, label), None
        if node["type"] == "approval":
            return await self._approval(ctx, plan, data, prev, label, state)
        if node["type"] == "end":
            template = data.get("template") or "{{prev}}"
            return render(template, outputs, prev, request, state["feedback"]), None, None
        return prev, None, None

    async def _condition(self, ctx, agents, data, text: str, label: str) -> str:
        mode, value = data.get("mode", "contains"), str(data.get("value", ""))
        if mode == "contains":
            ok = value.lower() in text.lower()
        elif mode == "regex":
            ok = re.search(value, text, re.I | re.M) is not None
        else:
            agent = agents[data["agent_id"]]
            question = (
                f"{value or 'Is the following text acceptable?'}\n\n<text>\n{text}\n</text>\n\n"
                "Answer with exactly one word: YES or NO."
            )
            reply = await run_agent(ctx, agent, [ChatMessage(role="user", text=question)], label=label)
            ok = bool(re.match(r"\s*(yes|ano|true)\b", reply, re.I))
        await ctx.emit("notice", level="info", kind="workflow_branch", text=f"{label}: {'yes' if ok else 'no'}")
        return "true" if ok else "false"

    async def _approval(self, ctx, plan, data, text: str, label: str, state):
        agent = plan.lead
        span, call_id = uuid.uuid4().hex[:12], f"wf_{uuid.uuid4().hex[:8]}"
        question = data.get("question") or "Approve this result?"
        # Shown in the activity like an agent's question; the answer decides the branch.
        await ctx.emit(
            "agent_started",
            agent,
            span=span,
            parent_span=None,
            model="",
            provider="",
            color="",
            label=label,
            task=text[:2000],
        )
        await ctx.emit(
            "tool_call", agent, span=span, call_id=call_id, tool="ask_user", arguments={"question": question}
        )
        answer = await ctx.ask_user(agent, span, call_id, f"{question}\n\n{text[:4000]}", ["Schválit", "Zamítnout"])
        approved = answer.strip().lower().startswith(APPROVE_WORDS)
        if not approved:
            note = answer.strip()
            state["feedback"] = "" if note.lower() in ("zamítnout", "reject", "no", "ne") else note
        await ctx.emit(
            "tool_result", agent, span=span, call_id=call_id, tool="ask_user", content=answer, is_error=False
        )
        await ctx.emit("agent_finished", agent, span=span, text=answer)
        return text, "true" if approved else "false", None
