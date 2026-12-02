"""Per-run state: event stream, budget, approvals and resolved agents."""

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..db import SessionLocal
from ..models import RunEvent, RunUsage, utcnow
from ..pricing import cost_of
from ..providers.base import Usage
from ..tools.base import Tool
from .bus import bus, notification
from .routing import Routing

log = logging.getLogger(__name__)

WARN_AT = 0.8  # share of a limit at which the run warns once

# Streamed fragments are only kept in memory; everything else is persisted.
TRANSIENT_EVENTS = {"text_delta", "thinking_delta"}


class LimitExceeded(Exception):
    pass


@dataclass
class AgentRuntime:
    """An agent with everything resolved for one run (tools, decrypted key)."""

    id: str
    name: str
    description: str
    system_prompt: str
    provider: str
    model: str
    params: dict[str, Any]
    tools: list[tuple[Tool, bool]]  # (tool, requires approval)
    max_steps: int
    color: str = ""
    api_key: str | None = None
    base_url: str | None = None
    routing: Routing = field(default_factory=Routing)
    version: int = 0  # the agent's configuration version this run uses


@dataclass
class Budget:
    max_cost_usd: float | None
    max_tokens: int | None
    pricing_overrides: dict[str, Any] = field(default_factory=dict)
    cost_usd: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    unpriced_models: set[str] = field(default_factory=set)

    @property
    def tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def record(self, model: str, usage: Usage) -> float:
        self.input_tokens += usage.input_tokens + usage.cache_read_tokens + usage.cache_write_tokens
        self.output_tokens += usage.output_tokens
        cost = cost_of(model, usage, self.pricing_overrides)
        if cost is None:
            self.unpriced_models.add(model)
            cost = 0.0
        self.cost_usd += cost
        return cost

    def exceeded(self) -> str | None:
        if self.max_cost_usd is not None and self.cost_usd >= self.max_cost_usd:
            return f"cost limit ${self.max_cost_usd:.2f} reached (${self.cost_usd:.4f})"
        if self.max_tokens is not None and self.tokens >= self.max_tokens:
            return f"token limit {self.max_tokens:,} reached ({self.tokens:,})"
        return None

    def check(self) -> None:
        if reason := self.exceeded():
            raise LimitExceeded(reason)


class RunContext:
    def __init__(
        self,
        run_id: str,
        room_id: str,
        workspace: Path,
        budget: Budget,
        approvals_enabled: bool,
        agents: dict[str, AgentRuntime],
        options: dict[str, Any],
    ) -> None:
        self.run_id = run_id
        self.room_id = room_id
        from .. import buildings

        # The building the run belongs to (its tasks inherit it; also shown to the alpha area).
        self.building_id = buildings.current().id
        self.workspace = workspace
        self.budget = budget
        self.approvals_enabled = approvals_enabled
        self.agents = agents
        self.options = options
        self.events: list[dict[str, Any]] = []
        # Files attached to the user's message (images/PDFs reach the model natively).
        self.attachments: list = []
        self._subscribers: set[asyncio.Queue] = set()
        self._approvals: dict[str, asyncio.Future[bool]] = {}
        self._questions: dict[str, asyncio.Future[str]] = {}
        # What waits for the user (approvals and questions), for the "waiting for me" overview.
        self.pending: dict[str, dict] = {}
        self._seq = 0
        self.done = False
        self.depth = 0  # how many parent rooms delegated down to this run
        self.room_name = ""
        self.conversation_id = ""
        self.user_id: str | None = None  # who started the run (its spending is booked to them)
        # Set by the quality loop when the critic rejects an answer: agents with a stronger model switch to it.
        self.review_rejected = False
        self._warned: set[str] = set()
        self.start_notices: list[dict[str, Any]] = []  # emitted right after run_started (e.g. monthly limit warning)
        # Slightly in the past: coarse filesystem mtimes must not hide files written right away.
        self.started = time.time() - 1

    # --- spending -------------------------------------------------------------

    async def record_usage(
        self, agent: AgentRuntime | None, provider: str, model: str, usage: Usage, role: str = "main"
    ) -> float:
        """Count a model call toward the budget and the cost breakdown; warns near the limits."""
        cost = self.record_usage_sync(agent, provider, model, usage, role)
        await self._limit_warnings()
        return cost

    def record_usage_sync(
        self, agent: AgentRuntime | None, provider: str, model: str, usage: Usage, role: str = "tool"
    ) -> float:
        """The same without the warning events (for tools, which report spending synchronously)."""
        cost = self.budget.record(model, usage)
        with SessionLocal() as db:
            db.add(
                RunUsage(
                    run_id=self.run_id,
                    user_id=self.user_id,
                    room_id=self.room_id,
                    agent_id=agent.id if agent else None,
                    agent_name=agent.name if agent else "",
                    provider=provider,
                    model=model,
                    role=role,
                    input_tokens=usage.input_tokens + usage.cache_read_tokens + usage.cache_write_tokens,
                    output_tokens=usage.output_tokens,
                    cost_usd=cost,
                )
            )
            db.commit()
        return cost

    async def _limit_warnings(self) -> None:
        b = self.budget
        checks = [
            ("cost", b.cost_usd, b.max_cost_usd, lambda v: f"${v:.2f}"),
            ("tokens", b.tokens, b.max_tokens, lambda v: f"{int(v):,}"),
        ]
        for key, used, limit, fmt in checks:
            if limit and key not in self._warned and used >= WARN_AT * limit:
                self._warned.add(key)
                await self.emit(
                    "notice",
                    level="warning",
                    kind="limit_warning",
                    scope="run",
                    metric=key,
                    used=used,
                    limit=limit,
                    text=f"This run has used {used / limit:.0%} of the {key} it may spend "
                    f"({fmt(used)} of {fmt(limit)}).",
                )

    # --- events ---------------------------------------------------------------

    async def emit(self, type_: str, agent: AgentRuntime | None = None, **data: Any) -> dict[str, Any]:
        self._seq += 1
        event = {
            "seq": self._seq,
            "type": type_,
            "run_id": self.run_id,
            "agent_id": agent.id if agent else None,
            "agent_name": agent.name if agent else None,
            "ts": utcnow().isoformat(),
            "data": data,
        }
        self.events.append(event)
        if type_ not in TRANSIENT_EVENTS:
            self._persist(event)
        for q in list(self._subscribers):
            q.put_nowait(event)
        if type_ in ("approval_required", "question_asked", "run_finished", "notice"):
            from .. import notifications

            notifications.run_event(self, event)
        if item := notification(self, event):
            bus.publish(item)
            from .. import webhooks

            webhooks.run_event(item)
        return event

    def _persist(self, event: dict[str, Any]) -> None:
        payload = dict(event["data"])
        if event["agent_name"]:
            payload["_agent_name"] = event["agent_name"]
        with SessionLocal() as db:
            db.add(
                RunEvent(
                    run_id=self.run_id,
                    seq=event["seq"],
                    type=event["type"],
                    agent_id=event["agent_id"],
                    data=payload,
                )
            )
            db.commit()

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue()
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subscribers.discard(q)

    # --- approvals --------------------------------------------------------------

    async def request_approval(self, agent: AgentRuntime, span: str, call_id: str, tool: str, arguments: dict) -> bool:
        approval_id = uuid.uuid4().hex[:12]
        fut: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        self._approvals[approval_id] = fut
        self.pending[approval_id] = {
            "kind": "approval",
            "id": approval_id,
            "agent": agent.name,
            "agent_id": agent.id,
            "tool": tool,
            "arguments": arguments,
            "at": time.time(),
        }
        await self.emit(
            "approval_required",
            agent,
            approval_id=approval_id,
            span=span,
            call_id=call_id,
            tool=tool,
            arguments=arguments,
        )
        try:
            approved = await fut
        finally:
            self._approvals.pop(approval_id, None)
            self.pending.pop(approval_id, None)
        await self.emit(
            "approval_resolved", agent, approval_id=approval_id, span=span, call_id=call_id, approved=approved
        )
        return approved

    def resolve_approval(self, approval_id: str, approved: bool) -> bool:
        fut = self._approvals.get(approval_id)
        if fut is None or fut.done():
            return False
        fut.set_result(approved)
        return True

    # --- questions to the user -----------------------------------------------------

    async def ask_user(self, agent: AgentRuntime, span: str, call_id: str, question: str, options: list[str]) -> str:
        question_id = uuid.uuid4().hex[:12]
        fut: asyncio.Future[str] = asyncio.get_running_loop().create_future()
        self._questions[question_id] = fut
        self.pending[question_id] = {
            "kind": "question",
            "id": question_id,
            "agent": agent.name,
            "question": question,
            "options": options,
            "at": time.time(),
        }
        await self.emit(
            "question_asked",
            agent,
            question_id=question_id,
            span=span,
            call_id=call_id,
            question=question,
            options=options,
        )
        try:
            answer = await fut
        finally:
            self._questions.pop(question_id, None)
            self.pending.pop(question_id, None)
        await self.emit("question_answered", agent, question_id=question_id, span=span, call_id=call_id, answer=answer)
        return answer

    def answer_question(self, question_id: str, answer: str) -> bool:
        fut = self._questions.get(question_id)
        if fut is None or fut.done():
            return False
        fut.set_result(answer)
        return True

    @property
    def pending_approvals(self) -> list[str]:
        return list(self._approvals)
