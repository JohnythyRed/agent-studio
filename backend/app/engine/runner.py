"""Starts runs in the background and keeps the live ones in memory."""

import asyncio
import copy as _copy
import json
import logging
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import buildings, webhooks
from ..attachments import describe, load_attachment
from ..config import get_settings
from ..connectors.tools import agent_connector_tools
from ..custom_tools import runtime_for
from ..db import SessionLocal
from ..keys import MissingCredential, resolve_key
from ..mcp.tools import agent_mcp_tools
from ..models import Agent, Conversation, Floor, Message, Room, Run, UsageRecord, User, utcnow
from ..plugins import PROVIDERS, STRATEGIES, TOOLS
from ..prompts import compose as compose_prompt
from ..providers.base import CALL_TAGS, ChatMessage, ProviderError, call_tags
from ..settings_store import effective_limits, get_setting
from ..skills import SkillTool, prompt_section, skills_for
from ..tools.base import Tool
from ..tools.browser import browser_manager
from ..training import NETWORK_TOOLS
from ..trash import unavailable
from ..variables import render, room_variables
from .context import WARN_AT, AgentRuntime, Budget, LimitExceeded, RunContext
from .output import FORMAT_NOTE, output_schema
from .output import enforce as enforce_output
from .review import review_config, run_with_review
from .routing import ModelSlot, Routing, strong_triggers
from .strategies.base import RoomPlan, StrategyError

log = logging.getLogger(__name__)

# How many previous user/answer pairs of the conversation agents get as context.
HISTORY_TURNS = 10


def resolve_credential(db: Session, agent: Agent, room: Room | None) -> tuple[str | None, str | None]:
    """API key and base URL for an agent: agent key → room key → default key → env var."""
    return resolve_key(db, agent.provider, agent.credential_id, room, f"agent '{agent.name}'")


def with_wording(tool: Tool, entry: dict) -> Tool:
    """The tool as this agent describes it to the model (own description / parameter texts), else unchanged."""
    description = str(entry.get("description") or "").strip()[:4000]
    params = {k: str(v)[:2000] for k, v in (entry.get("param_descriptions") or {}).items() if str(v).strip()}
    if not description and not params:
        return tool
    copy = _copy.copy(tool)  # tools are shared instances: never change the registered one
    if description:
        copy.description = description
    if params:
        schema = _copy.deepcopy(tool.parameters)
        for key, text in params.items():
            if key in (schema.get("properties") or {}):
                schema["properties"][key]["description"] = text
        copy.parameters = schema
    return copy


def build_runtime(db: Session, agent: Agent, room: Room | None) -> AgentRuntime:
    api_key, base_url = resolve_credential(db, agent, room)
    tools = []
    offline = buildings.current().kind == "training"
    for entry in agent.tools or []:
        if offline and entry.get("name") in NETWORK_TOOLS:
            continue  # practice buildings stay offline
        tool = TOOLS.get(entry.get("name"))
        if tool is not None:
            tool = tool.bind(db, room)
        elif str(entry.get("name") or "").startswith("custom:"):
            tool = runtime_for(db, entry["name"])
        if tool is None:
            continue
        approval = entry.get("require_approval")
        tool = with_wording(tool, entry)
        tools.append((tool, tool.requires_approval_default if approval is None else bool(approval)))
    tools.extend(agent_mcp_tools(db, agent))
    tools.extend(agent_connector_tools(db, agent))
    # Skills: only names and descriptions go into the prompt; use_skill loads the rest when needed.
    skills = skills_for(db, agent, room)
    if skills:
        tools.append((SkillTool(skills), False))
    # {{variables}} of the room (and its parents) are filled in at every run.
    values = room_variables(db, room or db.get(Room, agent.room_id), lang=get_setting(db, "language") or "cs")
    system_prompt = render(compose_prompt(db, agent), values)
    if section := prompt_section(skills):
        system_prompt = f"{system_prompt}\n\n{section}" if system_prompt else section
    return AgentRuntime(
        routing=build_routing(db, agent, room),
        version=agent.version or 0,
        id=agent.id,
        name=agent.name,
        description=agent.description,
        system_prompt=system_prompt,
        provider=agent.provider,
        model=agent.model,
        # Unset parameters take the provider's defaults (the same values the editor shows).
        params={p.key: p.default for p in PROVIDERS[agent.provider].params} | dict(agent.params or {}),
        tools=tools,
        max_steps=agent.max_steps or 20,
        color=agent.color,
        api_key=api_key,
        base_url=base_url,
    )


def build_routing(db: Session, agent: Agent, room: Room | None) -> Routing:
    """The agent's optional cheaper and stronger models with their keys resolved."""
    cfg = agent.routing or {}
    routing = Routing()
    for role in ("cheap", "strong"):
        spec = cfg.get(role) or {}
        provider = PROVIDERS.get(spec.get("provider") or "")
        if not spec.get("model") or provider is None:
            continue
        try:
            api_key, base_url = resolve_key(db, provider.id, spec.get("credential_id"), room, f"agent '{agent.name}'")
        except MissingCredential as exc:
            routing.notes.append(f"The {role} model {spec['model']} is not used: {exc}")
            continue
        # The extra models run with their provider's defaults (the agent's own params belong to its model).
        params = {p.key: p.default for p in provider.params}
        if provider.id == agent.provider:
            params |= dict(agent.params or {})
        if role == "cheap" and "effort" in params:
            params["effort"] = "low"
        setattr(routing, role, ModelSlot(provider.id, spec["model"], params, api_key, base_url))
        if role == "strong":
            triggers = strong_triggers(spec)
            routing.tool_errors = triggers["tool_errors"]
            routing.steps_ratio = triggers["steps_ratio"]
            routing.on_review = triggers["on_review"]
    return routing


def floor_month_cost(db: Session, floor_id: str) -> float:
    """What the rooms of a floor spent this calendar month."""
    start = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    rooms = select(Room.id).where(Room.floor_id == floor_id)
    cost = db.scalar(
        select(func.coalesce(func.sum(Run.cost_usd), 0.0)).where(Run.started_at >= start, Run.room_id.in_(rooms))
    )
    return float(cost or 0.0)


def month_usage(db: Session, user_id: str | None = None) -> tuple[float, int]:
    """Spending this calendar month: the whole app, or one user's."""
    start = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    cost, tokens = db.execute(
        select(
            func.coalesce(func.sum(Run.cost_usd), 0.0),
            func.coalesce(func.sum(Run.input_tokens + Run.output_tokens), 0),
        ).where(Run.started_at >= start, *([Run.user_id == user_id] if user_id else []))
    ).one()
    # Indexing (embeddings, contextual chunks) counts toward the same monthly limits.
    extra_cost, extra_tokens = db.execute(
        select(
            func.coalesce(func.sum(UsageRecord.cost_usd), 0.0),
            func.coalesce(func.sum(UsageRecord.input_tokens + UsageRecord.output_tokens), 0),
        ).where(UsageRecord.created_at >= start, *([UsageRecord.user_id == user_id] if user_id else []))
    ).one()
    return float(cost) + float(extra_cost), int(tokens) + int(extra_tokens)


def _first(*values):
    """First value that is set: a room limit overrides the global default."""
    return next((v for v in values if v is not None), None)


def _min(*values):
    present = [v for v in values if v is not None]
    return min(present) if present else None


class RunManager:
    def __init__(self) -> None:
        self.active: dict[str, RunContext] = {}
        # Called with the run id after every run finished (e.g. the task board moves its card).
        self.finish_listeners: list = []
        self._tasks: dict[str, asyncio.Task] = {}

    async def start(
        self,
        conversation_id: str,
        user_text: str,
        attachments: list[dict] | None = None,
        parent_run_id: str | None = None,
        depth: int = 0,
        trigger: dict | None = None,
        auto_approve: bool = False,
        rerun_of: str | None = None,
        user_id: str | None = None,
        callback: dict | None = None,
        guard: dict | None = None,
    ) -> str:
        """Start a run; it belongs to `user_id` (default: the conversation's owner).

        `guard` narrows runs from outside (chat channels): {"tools": "all" | "safe" | "none", "max_cost_usd": n}.
        """
        attachments = attachments or []
        with SessionLocal() as db:
            conv = db.get(Conversation, conversation_id)
            if conv is None:
                raise LookupError("Conversation not found")
            room = db.get(Room, conv.room_id)
            room_name = room.name if room else ""
            assert room is not None
            # Archived and trashed rooms take no runs (chat, tasks, schedules, channels, sub-room calls).
            if why := unavailable(room):
                raise PermissionError(why)
            if any(ctx.room_id == room.id and not ctx.done for ctx in self.active.values()):
                raise RuntimeError("This room is already running; wait for it or stop it.")

            prev = db.scalars(
                select(Message)
                .where(Message.conversation_id == conv.id)
                .order_by(Message.created_at.desc())
                .limit(HISTORY_TURNS * 2)
            ).all()
            # Earlier attachments are referenced by path only; their content is not sent again.
            history = [
                ChatMessage(
                    role="user" if m.role == "user" else "assistant", text=m.content + describe(m.attachments or [])
                )
                for m in reversed(prev)
            ]
            # Providers expect the history to start with a user turn.
            while history and history[0].role != "user":
                history.pop(0)

            user_id = user_id or conv.user_id
            run = Run(
                user_id=user_id,
                conversation_id=conv.id,
                room_id=room.id,
                parent_run_id=parent_run_id,
                trigger=trigger,
                rerun_of=rerun_of,
                callback=callback,
            )
            db.add(run)
            db.flush()
            db.add(
                Message(conversation_id=conv.id, run_id=run.id, role="user", content=user_text, attachments=attachments)
            )
            if not conv.title:
                conv.title = user_text.strip().splitlines()[0][:80] if user_text.strip() else "…"
            conv.updated_at = utcnow()
            db.commit()
            run_id = run.id

            limits = effective_limits(db)
            room_limits = room.limits or {}
            spent_cost, spent_tokens = month_usage(db)
            monthly_cost = limits.get("monthly_cost_usd")
            monthly_tokens = limits.get("monthly_tokens")
            # Your own monthly limit (set on you, else on your role).
            user_cost = user_tokens = None
            my_cost = my_tokens = 0.0
            owner = db.get(User, user_id) if user_id else None
            if owner is not None:
                own = {**(owner.role.limits or {}), **(owner.limits or {})}
                user_cost, user_tokens = own.get("monthly_cost_usd"), own.get("monthly_tokens")
                if user_cost is not None or user_tokens is not None:
                    my_cost, my_tokens = month_usage(db, owner.id)
            # The floor's monthly budget covers all its rooms together.
            floor = db.get(Floor, room.floor_id) if room.floor_id else None
            floor_cost = floor.budget_usd if floor is not None else None
            floor_spent = floor_month_cost(db, floor.id) if floor_cost is not None else 0.0
            budget = Budget(
                max_cost_usd=_min(
                    _first(room_limits.get("max_cost_usd"), limits.get("max_cost_usd_per_run")),
                    None if monthly_cost is None else max(monthly_cost - spent_cost, 0),
                    None if user_cost is None else max(user_cost - my_cost, 0),
                    None if floor_cost is None else max(floor_cost - floor_spent, 0),
                ),
                max_tokens=_min(
                    _first(room_limits.get("max_tokens"), limits.get("max_tokens_per_run")),
                    None if monthly_tokens is None else max(monthly_tokens - spent_tokens, 0),
                    None if user_tokens is None else max(user_tokens - my_tokens, 0),
                ),
                pricing_overrides=get_setting(db, "pricing") or {},
            )
            if guard and guard.get("max_cost_usd") is not None:
                budget.max_cost_usd = _min(budget.max_cost_usd, float(guard["max_cost_usd"]))
            approvals = bool(get_setting(db, "approvals_enabled")) and room.approvals_enabled and not auto_approve

            setup_error = None
            plan = None
            agents: dict[str, AgentRuntime] = {}
            try:
                lead = db.get(Agent, room.lead_agent_id) if room.lead_agent_id else None
                strategy = STRATEGIES.get(room.strategy)
                if strategy is None:
                    raise StrategyError(f"Unknown strategy '{room.strategy}'")
                # The manager is always built; strategies that do not use a lead fall back to it
                # only when the room has no other agents.
                lead_rt = build_runtime(db, lead, room) if lead else None
                review = review_config(room.config or {})
                critic = next((m for m in room.members if review and m.id == review.critic_id), None)
                member_rts = [build_runtime(db, m, room) for m in room.members if m is not critic]
                critic_rt = build_runtime(db, critic, room) if critic else None
                plan = RoomPlan(lead=lead_rt, members=member_rts, critic=critic_rt)
                for rt in [lead_rt, *member_rts, critic_rt]:
                    if rt:
                        agents[rt.id] = rt
                        if guard and guard.get("tools") == "none":
                            rt.tools = []
                        elif guard and guard.get("tools") == "safe":
                            # Only tools that do not need approval: nothing that changes things outside.
                            rt.tools = [(tool, approval) for tool, approval in rt.tools if not approval]
            except (MissingCredential, StrategyError, ValueError) as exc:
                setup_error = str(exc)
            if agents:
                run_row = db.get(Run, run_id)
                run_row.agent_versions = {rt.id: rt.version for rt in agents.values()}
                db.commit()

            workspace = get_settings().workspaces_dir / room.id
            workspace.mkdir(parents=True, exist_ok=True)
            ctx = RunContext(
                run_id=run_id,
                room_id=room.id,
                workspace=workspace,
                budget=budget,
                approvals_enabled=approvals,
                agents=agents,
                options=dict(room.config or {}),
            )
            strategy_id = room.strategy
            # Attachments of this message: sent natively to the agent that receives the user's message.
            try:
                ctx.attachments = [load_attachment(workspace, meta) for meta in attachments]
            except (OSError, ValueError) as exc:
                setup_error = setup_error or f"Cannot read an attachment: {exc}"
            user_text = user_text + describe(attachments)

        ctx.depth = depth
        ctx.room_name, ctx.conversation_id, ctx.user_id = room_name, conversation_id, user_id
        for scope, label, spent, limit, fmt in (
            ("month", "cost", spent_cost, monthly_cost, lambda v: f"${v:.2f}"),
            ("month", "tokens", spent_tokens, monthly_tokens, lambda v: f"{int(v):,}"),
            ("user", "cost", my_cost, user_cost, lambda v: f"${v:.2f}"),
            ("user", "tokens", my_tokens, user_tokens, lambda v: f"{int(v):,}"),
            ("floor", "cost", floor_spent, floor_cost, lambda v: f"${v:.2f}"),
        ):
            if limit and spent >= WARN_AT * limit:
                ctx.start_notices.append(
                    {
                        "scope": scope,
                        "metric": label,
                        "used": spent,
                        "limit": limit,
                        "text": f"This month's {label} are at {spent / limit:.0%} of the monthly limit "
                        f"({fmt(spent)} of {fmt(limit)}).",
                    }
                )
        self.active[run_id] = ctx
        self._tasks[run_id] = asyncio.create_task(
            self._execute(ctx, strategy_id, plan, history, user_text, conversation_id, setup_error)
        )
        return run_id

    async def _execute(self, ctx, strategy_id, plan, history, user_text, conversation_id, setup_error):
        status, error, answer, author = "completed", None, None, None
        CALL_TAGS.set(call_tags(buildings.current().slug, ctx.room_name or ctx.room_id))
        ctx.output = None
        await ctx.emit(
            "run_started",
            strategy=strategy_id,
            approvals_enabled=ctx.approvals_enabled,
            max_cost_usd=ctx.budget.max_cost_usd,
            max_tokens=ctx.budget.max_tokens,
        )
        for notice in ctx.start_notices:
            await ctx.emit("notice", level="warning", kind="limit_warning", **notice)
        try:
            if setup_error:
                raise StrategyError(setup_error)
            strategy = STRATEGIES[strategy_id]
            review = review_config(ctx.options)
            schema = output_schema(ctx.options)
            if schema:
                # Tell the team the required format up front (the stored message keeps your text).
                user_text += FORMAT_NOTE.format(schema=json.dumps(schema, ensure_ascii=False, indent=2))
            if plan.critic and review:

                async def attempt(extra, prompt):
                    return await strategy.run(ctx, plan, [*history, *extra], prompt)

                answer, author = await run_with_review(ctx, plan.critic, review, attempt, user_text)
            else:
                answer, author = await strategy.run(ctx, plan, history, user_text)
            if schema and answer:
                answer, ctx.output = await enforce_output(ctx, plan.lead, schema, answer)
        except LimitExceeded as exc:
            status, error = "limit_reached", str(exc)
        except asyncio.CancelledError:
            status, error = "cancelled", "Stopped by user"
        except (ProviderError, StrategyError, MissingCredential) as exc:
            status, error = "failed", str(exc)
        except Exception as exc:
            log.exception("Run %s crashed", ctx.run_id)
            status, error = "failed", f"Internal error: {type(exc).__name__}: {exc}"
        finally:
            await self._finish(ctx, conversation_id, status, error, answer, author)

    async def _finish(self, ctx, conversation_id, status, error, answer, author):
        await browser_manager.close_run(ctx.run_id)
        b = ctx.budget
        files = changed_files(ctx.workspace, ctx.started)
        with SessionLocal() as db:
            run = db.get(Run, ctx.run_id)
            if run is not None:
                run.status = status
                run.error = error
                run.input_tokens = b.input_tokens
                run.output_tokens = b.output_tokens
                run.cost_usd = b.cost_usd
                run.files = files
                run.output = getattr(ctx, "output", None)
                run.finished_at = utcnow()
            if answer:
                db.add(
                    Message(
                        conversation_id=conversation_id,
                        run_id=ctx.run_id,
                        role="assistant",
                        content=answer,
                        agent_id=author,
                    )
                )
            db.commit()
        if b.unpriced_models:
            await ctx.emit(
                "notice",
                level="warning",
                text="No price known for: "
                + ", ".join(sorted(b.unpriced_models))
                + " – cost is not counted. Add it under Settings → Pricing.",
            )
        await ctx.emit(
            "run_finished",
            status=status,
            error=error,
            answer=answer,
            author_id=author,
            cost_usd=b.cost_usd,
            input_tokens=b.input_tokens,
            output_tokens=b.output_tokens,
            files=files,
            output=getattr(ctx, "output", None),
        )
        ctx.done = True
        try:
            webhooks.run_finished(ctx.run_id)
        except Exception:  # a broken webhook config must never break the run
            log.exception("Webhooks for run %s failed", ctx.run_id)
        self.active.pop(ctx.run_id, None)
        self._tasks.pop(ctx.run_id, None)
        for listener in self.finish_listeners:
            try:
                await listener(ctx.run_id)
            except Exception:
                log.exception("Run finish listener failed for %s", ctx.run_id)

    async def run_child(self, parent_run_id: str, room_id: str, task: str, span: str, call_id: str) -> dict:
        """Run `task` in a sub-room (new conversation there) and wait for it to finish."""
        from ..tools.rooms import MAX_DEPTH

        parent = self.active.get(parent_run_id)
        if parent is None:
            raise LookupError("The delegating run is no longer active")
        if parent.depth + 1 > MAX_DEPTH:
            raise RuntimeError(f"Delegation is nested too deep (max {MAX_DEPTH} levels)")
        with SessionLocal() as db:
            room = db.get(Room, room_id)
            parent_room = db.get(Room, parent.room_id)
            if room is None or parent_room is None or room.parent_room_id != parent_room.id:
                raise LookupError("The sub-room does not exist (anymore)")
            if why := unavailable(room):
                raise LookupError(f"The sub-room cannot run: {why}")
            first_line = task.strip().splitlines()[0] if task.strip() else "…"
            conv = Conversation(
                room_id=room.id, title=f"↳ {parent_room.name}: {first_line}"[:80], user_id=parent.user_id
            )
            db.add(conv)
            db.commit()
            conv_id, room_name = conv.id, room.name
            parent_info = {"kind": "subroom", "name": parent_room.name, "room_id": parent_room.id}
        run_id = await self.start(
            conv_id,
            task,
            parent_run_id=parent_run_id,
            depth=parent.depth + 1,
            trigger=parent_info,
            user_id=parent.user_id,
        )
        child = self._tasks[run_id]
        await parent.emit(
            "subrun_started",
            span=span,
            call_id=call_id,
            run_id=run_id,
            room_id=room_id,
            room_name=room_name,
            conversation_id=conv_id,
        )
        try:
            await asyncio.shield(child)
        except asyncio.CancelledError:
            # The parent was stopped: stop the sub-room too.
            self.cancel(run_id)
            await asyncio.gather(child, return_exceptions=True)
            raise
        with SessionLocal() as db:
            run = db.get(Run, run_id)
            answer = db.scalar(select(Message.content).where(Message.run_id == run_id, Message.role == "assistant"))
            result = {
                "status": run.status,
                "error": run.error,
                "answer": answer,
                "files": run.files or [],
                "cost_usd": run.cost_usd,
            }
        await parent.emit(
            "subrun_finished",
            span=span,
            call_id=call_id,
            run_id=run_id,
            status=result["status"],
            cost_usd=result["cost_usd"],
        )
        return result

    def cancel(self, run_id: str) -> bool:
        task = self._tasks.get(run_id)
        if task is None or task.done():
            return False
        task.cancel()
        return True

    def resolve_approval(self, run_id: str, approval_id: str, approved: bool) -> bool:
        ctx = self.active.get(run_id)
        return bool(ctx and ctx.resolve_approval(approval_id, approved))

    async def shutdown(self) -> None:
        for task in list(self._tasks.values()):
            task.cancel()
        await asyncio.gather(*self._tasks.values(), return_exceptions=True)


manager = RunManager()


def changed_files(workspace: Path, since: float, limit: int = 50) -> list[dict]:
    """Workspace files written during the run (uploads of the user excluded), newest first."""
    found = []
    if not workspace.is_dir():
        return found
    for p in workspace.rglob("*"):
        rel = p.relative_to(workspace)
        if rel.parts[0] in ("uploads", ".git") or not p.is_file():
            continue
        stat = p.stat()
        if stat.st_mtime >= since:
            found.append((stat.st_mtime, {"path": rel.as_posix(), "size": stat.st_size}))
    found.sort(key=lambda x: x[0], reverse=True)
    return [f for _, f in found[:limit]]


def mark_interrupted_runs() -> None:
    """Runs left 'running' by a previous process can never finish."""
    with SessionLocal() as db:
        for run in db.scalars(select(Run).where(Run.status == "running")):
            run.status = "failed"
            run.error = "Interrupted by an app restart"
            run.finished_at = utcnow()
        db.commit()
