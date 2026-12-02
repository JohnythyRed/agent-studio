"""Test sets (evals): run a list of tasks against a room, check the answers, score them with a judge.

Every case runs as an ordinary run (its own conversation owned by whoever started the eval), one
after another. Then the deterministic checks run and, if the case has an expected answer or
criteria, a judge model scores it 0–10. Results stay for comparing quality across agent versions.
"""

import asyncio
import logging
import re
import time
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select

from .db import SessionLocal
from .engine.output import extract_json, validate
from .engine.review import parse_verdict
from .keys import MissingCredential, resolve_key
from .knowledge.service import record_indexing_usage
from .models import Agent, Conversation, EvalCase, EvalResult, EvalRun, EvalSet, Message, Room, Run
from .plugins import PROVIDERS
from .providers.base import ChatMessage, ChatRequest, ProviderError, StreamCallbacks

log = logging.getLogger(__name__)

CHECK_TYPES = ("contains", "not_contains", "regex", "json_schema", "max_cost_usd", "max_tokens", "status")
ROOM_WAIT_SECONDS = 600

JUDGE_SYSTEM = """You grade answers of an AI team against a test case. <eval_judge>
Be strict and concrete. Score 0-10 (10 = perfect). Reply with ONLY a JSON object:
{"pass": true|false, "score": 0-10, "feedback": "why, briefly, in the language of the task"}"""

JUDGE_PROMPT = """<task>
{task}
</task>

<expected>
{expected}
</expected>

<criteria>
{criteria}
</criteria>

<answer>
{answer}
</answer>

Grade the answer."""


def validate_checks(checks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for c in checks:
        kind = c.get("type")
        if kind not in CHECK_TYPES:
            raise ValueError(f"Unknown check '{kind}'")
        value = c.get("value")
        if kind == "regex":
            try:
                re.compile(str(value))
            except re.error as exc:
                raise ValueError(f"Invalid regular expression: {exc}") from exc
        if kind in ("max_cost_usd", "max_tokens"):
            try:
                value = float(value)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"'{kind}' needs a number") from exc
        if kind == "json_schema" and not isinstance(value, dict):
            raise ValueError("'json_schema' needs a JSON schema object")
        out.append({"type": kind, "value": value})
    return out


def run_checks(checks: list[dict[str, Any]], answer: str, run: Run) -> list[dict[str, Any]]:
    results = [{"type": "status", "passed": run.status == "completed", "detail": run.status}]
    low = answer.lower()
    for c in checks:
        kind, value = c["type"], c.get("value")
        if kind == "status":
            results[0] = {"type": "status", "passed": run.status == str(value), "detail": run.status}
            continue
        if kind == "contains":
            ok, detail = str(value).lower() in low, str(value)
        elif kind == "not_contains":
            ok, detail = str(value).lower() not in low, str(value)
        elif kind == "regex":
            ok, detail = re.search(str(value), answer, re.I | re.M) is not None, str(value)
        elif kind == "json_schema":
            try:
                problems = validate(value, extract_json(answer))
            except ValueError as exc:
                problems = [str(exc)]
            ok, detail = not problems, "; ".join(problems[:3]) or "OK"
        elif kind == "max_cost_usd":
            ok, detail = run.cost_usd <= float(value), f"${run.cost_usd:.4f} ≤ ${float(value):.4f}"
        else:  # max_tokens
            tokens = run.input_tokens + run.output_tokens
            ok, detail = tokens <= float(value), f"{tokens:,} ≤ {int(float(value)):,}"
        results.append({"type": kind, "passed": ok, "detail": detail})
    return results


async def judge(db, eval_set: EvalSet, room: Room, case: EvalCase, answer: str, user_id: str | None):
    """(verdict dict, cost) – uses the set's judge model or the room manager's."""
    spec = dict(eval_set.judge or {})
    if not spec.get("provider") or not spec.get("model"):
        lead = db.get(Agent, room.lead_agent_id) if room.lead_agent_id else None
        if lead is None:
            raise ProviderError("The room has no manager to act as the judge")
        spec = {"provider": lead.provider, "model": lead.model, "credential_id": lead.credential_id}
    provider = PROVIDERS.get(spec["provider"])
    if provider is None:
        raise ProviderError(f"Unknown judge provider '{spec['provider']}'")
    api_key, base_url = resolve_key(db, provider.id, spec.get("credential_id"), room, "the eval judge")
    params = {p.key: p.default for p in provider.params}
    params.pop("show_thinking", None)
    prompt = JUDGE_PROMPT.format(
        task=case.input, expected=case.expected or "-", criteria=case.criteria or "-", answer=answer[:60_000]
    )
    resp = await provider.chat(
        ChatRequest(
            model=spec["model"],
            system=JUDGE_SYSTEM,
            messages=[ChatMessage(role="user", text=prompt)],
            tools=[],
            params=params,
            api_key=api_key,
            base_url=base_url,
        ),
        StreamCallbacks(),
    )
    cost = record_indexing_usage(db, "eval", None, resp.model or spec["model"], resp.usage, user_id)
    return parse_verdict(resp.message.text), cost


class EvalManager:
    def __init__(self) -> None:
        self._tasks: dict[str, asyncio.Task] = {}

    def start(self, eval_run_id: str) -> None:
        self._tasks[eval_run_id] = asyncio.create_task(self._run(eval_run_id))

    def cancel(self, eval_run_id: str) -> bool:
        task = self._tasks.get(eval_run_id)
        if task is None or task.done():
            return False
        task.cancel()
        return True

    async def wait(self, eval_run_id: str) -> None:
        task = self._tasks.get(eval_run_id)
        if task:
            await asyncio.gather(task, return_exceptions=True)

    async def _run(self, eval_run_id: str) -> None:
        status, error = "completed", None
        try:
            await self._cases(eval_run_id)
        except asyncio.CancelledError:
            status, error = "cancelled", "Stopped"
        except Exception as exc:
            log.exception("Eval run %s failed", eval_run_id)
            status, error = "failed", f"{type(exc).__name__}: {exc}"
        finally:
            with SessionLocal() as db:
                er = db.get(EvalRun, eval_run_id)
                if er is not None:
                    er.status, er.error, er.finished_at = status, error, datetime.now(UTC)
                    er.summary = summarize(er.results)
                    for r in er.results:
                        if r.status in ("pending", "running"):
                            r.status = "error" if status != "cancelled" else "pending"
                    db.commit()
            self._tasks.pop(eval_run_id, None)
            from . import notifications

            notifications.eval_finished(eval_run_id)

    async def _cases(self, eval_run_id: str) -> None:
        from .engine.runner import manager

        with SessionLocal() as db:
            er = db.get(EvalRun, eval_run_id)
            eval_set = db.get(EvalSet, er.set_id)
            items = [(r.id, r.case_id) for r in er.results]
            meta = (er.room_id, er.user_id, er.auto_approve, eval_set.name)
        room_id, user_id, auto_approve, set_name = meta
        for result_id, case_id in items:
            with SessionLocal() as db:
                case = db.get(EvalCase, case_id) if case_id else None
                result = db.get(EvalResult, result_id)
                if case is None:
                    result.status, result.feedback = "error", "The test case was deleted"
                    db.commit()
                    continue
                conv = Conversation(
                    room_id=room_id,
                    title=f"🧪 {set_name}: {case.name or f'#{result.position + 1}'}"[:300],
                    user_id=user_id,
                )
                db.add(conv)
                db.flush()
                result.status = "running"
                result.conversation_id = conv.id
                db.commit()
                conv_id, text = conv.id, case.input
            await _wait_for_room(manager, room_id)
            started = time.monotonic()
            run_id = await manager.start(
                conv_id,
                text,
                trigger={"kind": "eval", "name": set_name, "eval_run_id": eval_run_id},
                auto_approve=auto_approve,
                user_id=user_id,
            )
            task = manager._tasks.get(run_id)
            try:
                if task:
                    await asyncio.shield(task)
            except asyncio.CancelledError:
                manager.cancel(run_id)
                raise
            await self._grade(eval_run_id, result_id, run_id, time.monotonic() - started)

    async def _grade(self, eval_run_id: str, result_id: int, run_id: str, duration: float) -> None:
        with SessionLocal() as db:
            result = db.get(EvalResult, result_id)
            er = db.get(EvalRun, eval_run_id)
            eval_set = db.get(EvalSet, er.set_id)
            case = db.get(EvalCase, result.case_id)
            room = db.get(Room, er.room_id)
            run = db.get(Run, run_id)
            answer = db.scalar(select(Message.content).where(Message.run_id == run_id, Message.role == "assistant"))
            answer = answer or ""
            checks = run_checks(case.checks or [], answer, run)
            passed = all(c["passed"] for c in checks)
            score, feedback, judge_cost = None, "", 0.0
            if run.status == "completed" and (case.expected.strip() or case.criteria.strip()):
                try:
                    verdict, judge_cost = await judge(db, eval_set, room, case, answer, er.user_id)
                    score, feedback = verdict["score"], verdict["feedback"]
                    judged_ok = verdict["passed"] and (score is None or score >= eval_set.pass_score)
                    passed = passed and judged_ok
                except (ProviderError, MissingCredential) as exc:
                    feedback, passed = f"Judge failed: {exc}", False
            if er.agent_versions is None:
                er.agent_versions = run.agent_versions
            result.run_id = run_id
            result.status = "done"
            result.passed, result.score, result.checks, result.feedback = passed, score, checks, feedback
            result.answer = answer[:100_000]
            result.cost_usd = run.cost_usd + judge_cost
            result.duration_s = round(duration, 2)
            er.summary = summarize(er.results)
            db.commit()


async def _wait_for_room(manager, room_id: str) -> None:
    """Runs of one room are sequential: wait until the room is free (e.g. you are using it)."""
    deadline = time.monotonic() + ROOM_WAIT_SECONDS
    while any(ctx.room_id == room_id and not ctx.done for ctx in manager.active.values()):
        if time.monotonic() > deadline:
            raise RuntimeError("The room stayed busy for too long")
        await asyncio.sleep(1)


def summarize(results: list[EvalResult]) -> dict[str, Any]:
    done = [r for r in results if r.status == "done"]
    scores = [r.score for r in done if r.score is not None]
    return {
        "cases": len(results),
        "done": len(done),
        "passed": sum(1 for r in done if r.passed),
        "failed": sum(1 for r in done if r.passed is False),
        "errors": sum(1 for r in results if r.status == "error"),
        "avg_score": round(sum(scores) / len(scores), 2) if scores else None,
        "cost_usd": round(sum(r.cost_usd or 0 for r in results), 6),
    }


def case_out(c: EvalCase) -> dict[str, Any]:
    return {
        "id": c.id,
        "name": c.name,
        "input": c.input,
        "expected": c.expected,
        "criteria": c.criteria,
        "checks": c.checks or [],
    }


eval_manager = EvalManager()


def mark_interrupted_evals() -> None:
    """Eval runs left 'running' by a previous process cannot continue."""
    with SessionLocal() as db:
        for er in db.scalars(select(EvalRun).where(EvalRun.status == "running")):
            er.status, er.error, er.finished_at = "failed", "Interrupted by an app restart", datetime.now(UTC)
        db.commit()
