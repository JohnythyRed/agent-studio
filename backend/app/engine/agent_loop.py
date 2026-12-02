"""The agent loop: call the model, run requested tools, repeat until it answers."""

import asyncio
import json
import re
import uuid
from typing import Any

from .. import approvals, audit
from ..plugins import PROVIDERS
from ..providers.base import ChatMessage, ChatRequest, ProviderError, StreamCallbacks, ToolCall, ToolResult, ToolSpec
from ..tools.base import Tool, ToolContext, ToolError
from .context import AgentRuntime, RunContext
from .routing import ModelSlot, adapt_history

RESULT_PREVIEW_CHARS = 4000
RETRY_DELAY = 2.0  # seconds before the 1st retry of a failed model call (doubled for the 2nd)


def _validate(tool: Tool, args: dict[str, Any]) -> str | None:
    if "__invalid_json__" in args:
        return "Arguments were not valid JSON."
    missing = [k for k in tool.parameters.get("required", []) if k not in args]
    if missing:
        return f"Missing required arguments: {', '.join(missing)}"
    return None


def _sensitive(tool, arguments: dict) -> bool:
    pattern = getattr(tool, "approval_if", "")
    if not pattern:
        return False
    try:
        return re.search(pattern, json.dumps(arguments, ensure_ascii=False), re.IGNORECASE) is not None
    except re.error:
        return True  # a broken rule must fail safe


async def run_agent(
    ctx: RunContext,
    agent: AgentRuntime,
    history: list[ChatMessage],
    extra_tools: list[Tool] | None = None,
    system_suffix: str = "",
    parent_span: str | None = None,
    label: str = "",
) -> str:
    """Run `agent` on `history` (ending with a user message) and return its final answer."""
    if agent.provider not in PROVIDERS:
        raise ProviderError(f"Unknown provider '{agent.provider}' for agent {agent.name}")

    span = uuid.uuid4().hex[:12]
    tools: dict[str, tuple[Tool, bool]] = {t.name: (t, approval) for t, approval in agent.tools}
    for t in extra_tools or []:
        tools[t.name] = (t, False)
    specs = [ToolSpec(t.name, t.description, t.parameters) for t, _ in tools.values()]
    system = "\n\n".join(s for s in (agent.system_prompt, system_suffix) if s)
    messages = list(history)
    task_preview = history[-1].text if history else ""

    await ctx.emit(
        "agent_started",
        agent,
        span=span,
        parent_span=parent_span,
        model=agent.model,
        provider=agent.provider,
        color=agent.color,
        label=label,
        task=task_preview[:2000],
    )

    async def on_text(delta: str) -> None:
        await ctx.emit("text_delta", agent, span=span, text=delta)

    async def on_thinking(delta: str) -> None:
        await ctx.emit("thinking_delta", agent, span=span, text=delta)

    async def execute(call: ToolCall, truncated: bool) -> ToolResult:
        await ctx.emit("tool_call", agent, span=span, call_id=call.id, tool=call.name, arguments=call.arguments)
        result = await _execute(call, truncated)
        await ctx.emit(
            "tool_result",
            agent,
            span=span,
            call_id=call.id,
            tool=call.name,
            content=result.content[:RESULT_PREVIEW_CHARS],
            is_error=result.is_error,
        )
        return result

    async def _execute(call: ToolCall, truncated: bool) -> ToolResult:
        def err(msg: str) -> ToolResult:
            return ToolResult(call.id, call.name, msg, is_error=True)

        if truncated:
            return err("The response hit max_tokens, so these arguments may be incomplete. Retry with smaller input.")
        entry = tools.get(call.name)
        if entry is None:
            return err(f"Unknown tool '{call.name}'")
        tool, needs_approval = entry
        if problem := _validate(tool, call.arguments):
            return err(problem)
        if _sensitive(tool, call.arguments):
            # A sensitive action (order, payment, login …): a person decides, never a rule or auto-approve.
            if not ctx.approvals_enabled:
                return err(
                    "Citlivá akce (objednávka, platba, přihlášení) – bez člověka ji nelze provést. "
                    "Zastav se a předej prohlížeč Janovi (atlas_handoff)."
                )
            if not await ctx.request_approval(agent, span, call.id, call.name, call.arguments):
                return err("The user declined this action. Do not retry it; continue without it or ask.")
        elif needs_approval and ctx.approvals_enabled:
            if rule := approvals.rule_for(ctx.options, agent.id, call.name):
                # The room's rule approves it without asking; the timeline still shows that.
                await ctx.emit("approval_auto", agent, span=span, call_id=call.id, tool=call.name, rule_id=rule["id"])
            elif not await ctx.request_approval(agent, span, call.id, call.name, call.arguments):
                return err("The user declined this action. Do not retry it; continue without it or ask.")
        tctx = ToolContext(
            workspace=ctx.workspace,
            run_id=ctx.run_id,
            agent_id=agent.id,
            agent_name=agent.name,
            span=span,
            call_id=call.id,
            room_id=ctx.room_id,
            user_id=ctx.user_id,
            record_usage=lambda model, usage: ctx.record_usage_sync(agent, "", model, usage, "tool"),
            ask=lambda question, options: ctx.ask_user(agent, span, call.id, question, options),
        )
        if tool.requires_approval_default:  # actions that change things outside the conversation
            await asyncio.to_thread(
                audit.record,
                f"agent:tool:{call.name}",
                source="agent",
                user_id=ctx.user_id,
                source_detail=agent.name,
                target_type="run",
                target_id=ctx.run_id,
                room_id=ctx.room_id,
                details={"arguments": json.dumps(call.arguments, ensure_ascii=False)[:500]},
            )
        try:
            output = await tool.run(call.arguments, tctx)
        except ToolError as exc:
            return err(str(exc))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # a tool bug must not kill the whole run
            return err(f"{type(exc).__name__}: {exc}")
        return ToolResult(call.id, call.name, output if isinstance(output, str) else json.dumps(output))

    main = ModelSlot(agent.provider, agent.model, agent.params, agent.api_key, agent.base_url)
    routing = agent.routing
    for note in routing.notes:
        await ctx.emit("notice", agent, span=span, level="warning", text=note)
    escalated = False
    error_streak = 0

    async def call(slot: ModelSlot, role: str, stream: bool):
        provider = PROVIDERS.get(slot.provider)
        if provider is None:
            raise ProviderError(f"Unknown provider '{slot.provider}' for agent {agent.name}")
        resp = await provider.chat(
            ChatRequest(
                model=slot.model,
                system=system,
                messages=adapt_history(messages, slot.origin),
                tools=specs,
                params=slot.params,
                api_key=slot.api_key,
                base_url=slot.base_url,
            ),
            StreamCallbacks(on_text=on_text, on_thinking=on_thinking) if stream else StreamCallbacks(),
        )
        resp.message.origin = slot.origin
        cost = await ctx.record_usage(agent, slot.provider, resp.model or slot.model, resp.usage, role)
        await ctx.emit(
            "llm_call",
            agent,
            span=span,
            step=step,
            model=resp.model,
            role=role,
            input_tokens=resp.usage.input_tokens,
            output_tokens=resp.usage.output_tokens,
            cache_read_tokens=resp.usage.cache_read_tokens,
            cost_usd=cost,
            run_cost_usd=ctx.budget.cost_usd,
            run_tokens=ctx.budget.tokens,
            stop_reason=resp.stop_reason,
        )
        return resp

    # Errors that another try cannot fix; anything else (a free model's broken output, a timeout, a 5xx,
    # a rate limit) is tried again, then handed to the stronger model when the agent has one.
    fatal = ("invalid API key", "not found", "Unknown provider")
    retries = 2

    async def call_retrying(slot: ModelSlot, role: str, stream: bool):
        for attempt in range(retries + 1):
            try:
                return await call(slot, role, stream)
            except ProviderError as exc:
                if attempt == retries or any(f in str(exc) for f in fatal):
                    raise
                await ctx.emit(
                    "notice",
                    agent,
                    span=span,
                    level="warning",
                    text=f"Model error, trying again ({attempt + 1}/{retries}): {str(exc)[:200]}",
                )
                await asyncio.sleep(RETRY_DELAY * (attempt + 1))

    final_text = ""
    for step in range(1, agent.max_steps + 1):
        ctx.budget.check()
        if routing.strong and not escalated:
            reason, code, value = None, "", 0.0
            if routing.tool_errors and error_streak >= routing.tool_errors:
                reason, code, value = f"{error_streak} failed tool calls in a row", "tool_errors", error_streak
            elif routing.steps_ratio and step > max(1, int(agent.max_steps * routing.steps_ratio)):
                reason = f"more than {routing.steps_ratio:.0%} of the step limit used"
                code, value = "steps", routing.steps_ratio
            elif routing.on_review and ctx.review_rejected:
                reason, code = "the critic rejected the answer", "review"
            if reason:
                escalated = True
                await ctx.emit(
                    "model_switch",
                    agent,
                    span=span,
                    model=routing.strong.model,
                    provider=routing.strong.provider,
                    reason=reason,
                    reason_code=code,
                    value=value,
                )
        resp = None
        # Steps that only process tool results may go to the cheaper model ...
        if routing.cheap and not escalated and messages and messages[-1].role == "tool":
            cheap = await call(routing.cheap, "cheap", stream=False)
            # ... but the final answer always comes from the main (or stronger) model.
            if cheap.message.tool_calls and cheap.stop_reason not in ("refusal", "max_tokens"):
                resp = cheap
        if resp is None:
            try:
                resp = await call_retrying(
                    routing.strong if escalated else main, "strong" if escalated else "main", stream=True
                )
            except ProviderError as exc:
                if not routing.strong or escalated or any(f in str(exc) for f in fatal):
                    raise
                escalated = True
                await ctx.emit(
                    "model_switch",
                    agent,
                    span=span,
                    model=routing.strong.model,
                    provider=routing.strong.provider,
                    reason=f"the model kept failing: {str(exc)[:200]}",
                    reason_code="model_error",
                    value=retries + 1,
                )
                resp = await call_retrying(routing.strong, "strong", stream=True)
        messages.append(resp.message)
        await ctx.emit("agent_message", agent, span=span, step=step, text=resp.message.text)
        if resp.notice:
            await ctx.emit("notice", agent, span=span, level="warning", text=resp.notice)
        final_text = resp.message.text or final_text
        if not resp.message.tool_calls or resp.stop_reason == "refusal":
            break
        ctx.budget.check()
        truncated = resp.stop_reason == "max_tokens"
        results = await asyncio.gather(*(execute(c, truncated) for c in resp.message.tool_calls))
        messages.append(ChatMessage(role="tool", tool_results=list(results)))
        error_streak = error_streak + 1 if all(r.is_error for r in results) else 0
    else:
        await ctx.emit("notice", agent, span=span, level="warning", text=f"Step limit ({agent.max_steps}) reached.")

    await ctx.emit("agent_finished", agent, span=span, text=final_text)
    return final_text
