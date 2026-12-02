"""Statistics of rooms and agents: success rate, ratings, cost and time per run and task, tool errors,
the eval trend with regressions, and floor budgets. Everything is computed on request from runs, usage
rows, tool events, tasks and eval runs of a time window."""

from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .engine.runner import floor_month_cost
from .models import Agent, EvalRun, EvalSet, Floor, Room, Run, RunEvent, RunUsage, Task

FAILED = ("failed", "limit_reached")
# A drop this big between two finished eval runs of a set counts as a regression.
PASS_RATE_DROP = 0.1
SCORE_DROP = 1.0


def _aware(d: datetime | None) -> datetime | None:
    return d.replace(tzinfo=UTC) if d is not None and d.tzinfo is None else d


def _seconds(start: datetime, end: datetime) -> float:
    return (_aware(end) - _aware(start)).total_seconds()


def _rate(part: int, whole: int) -> float | None:
    return round(part / whole, 4) if whole else None


def compute(db: Session, room_ids: list[str], days: int = 30, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    since = now - timedelta(days=days)
    rooms = {r.id: r for r in db.scalars(select(Room).where(Room.id.in_(room_ids or [""])))}
    runs = db.scalars(
        select(Run).where(Run.room_id.in_(rooms or {""}), Run.started_at >= since, Run.status != "running")
    ).all()
    run_room = {r.id: r.room_id for r in runs}

    # Tool calls and their errors, per room and agent (from the stored tool_result events).
    tools_room: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    tools_agent: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    tool_names: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    agent_runs: dict[str, set[str]] = defaultdict(set)
    if run_room:
        rows = db.execute(
            select(
                RunEvent.run_id,
                RunEvent.agent_id,
                func.json_extract(RunEvent.data, "$.is_error"),
                func.json_extract(RunEvent.data, "$.tool"),
            ).where(RunEvent.run_id.in_(list(run_room)), RunEvent.type == "tool_result")
        ).all()
        for run_id, agent_id, is_error, tool in rows:
            err = 1 if is_error in (1, True, "true") else 0
            for bucket in (tools_room[run_room[run_id]], tools_agent[agent_id or ""], tool_names[str(tool)]):
                bucket[0] += 1
                bucket[1] += err

    # Cost per agent (usage rows) and which runs an agent took part in.
    agent_cost: dict[str, float] = defaultdict(float)
    agent_name: dict[str, str] = {}
    agent_room: dict[str, str] = {}
    if run_room:
        for u in db.scalars(select(RunUsage).where(RunUsage.run_id.in_(list(run_room)))):
            key = u.agent_id or ""
            agent_cost[key] += u.cost_usd or 0.0
            agent_name.setdefault(key, u.agent_name)
            agent_room.setdefault(key, u.room_id)
            agent_runs[key].add(u.run_id)
    status = {r.id: r.status for r in runs}

    per_room = []
    for rid, room in rooms.items():
        mine = [r for r in runs if r.room_id == rid]
        done = [r for r in mine if r.status == "completed"]
        failed = [r for r in mine if r.status in FAILED]
        durations = [_seconds(r.started_at, r.finished_at) for r in mine if r.finished_at and r.started_at]
        ratings = [r.rating for r in mine if r.rating]
        calls, errors = tools_room.get(rid, [0, 0])
        tasks = db.scalars(
            select(Task).where(
                Task.room_id == rid, Task.status == "done", Task.done_at >= since, Task.deleted_at.is_(None)
            )
        ).all()
        task_hours = [_seconds(t.started_at, t.done_at) / 3600 for t in tasks if t.started_at and t.done_at]
        task_costs = []
        for t in tasks:
            cost = (
                db.scalar(
                    select(func.coalesce(func.sum(Run.cost_usd), 0.0)).where(
                        Run.room_id == rid, Run.conversation_id == t.conversation_id
                    )
                )
                if t.conversation_id
                else 0.0
            )
            task_costs.append(float(cost or 0.0))
        cost = sum(r.cost_usd or 0 for r in mine)
        per_room.append(
            {
                "room_id": rid,
                "name": room.name,
                "floor_id": room.floor_id,
                "runs": len(mine),
                "completed": len(done),
                "failed": len(failed),
                "success_rate": _rate(len(done), len(done) + len(failed)),
                "avg_duration_s": round(sum(durations) / len(durations), 1) if durations else None,
                "cost_usd": round(cost, 4),
                "avg_cost_usd": round(cost / len(mine), 4) if mine else None,
                "rating_avg": round(sum(ratings) / len(ratings), 2) if ratings else None,
                "ratings": len(ratings),
                "tool_calls": calls,
                "tool_errors": errors,
                "tool_error_rate": _rate(errors, calls),
                "tasks_done": len(tasks),
                "avg_task_hours": round(sum(task_hours) / len(task_hours), 2) if task_hours else None,
                "avg_task_cost_usd": round(sum(task_costs) / len(task_costs), 4) if task_costs else None,
            }
        )
    per_room.sort(key=lambda x: (-x["runs"], x["name"]))

    names = {a.id: a.name for a in db.scalars(select(Agent).where(Agent.room_id.in_(rooms or {""})))}
    per_agent = []
    for aid, run_set in agent_runs.items():
        ok = sum(1 for r in run_set if status.get(r) == "completed")
        bad = sum(1 for r in run_set if status.get(r) in FAILED)
        calls, errors = tools_agent.get(aid, [0, 0])
        per_agent.append(
            {
                "agent_id": aid or None,
                "name": names.get(aid) or agent_name.get(aid) or "?",
                "room_id": agent_room.get(aid),
                "room_name": rooms[agent_room[aid]].name if agent_room.get(aid) in rooms else "",
                "runs": len(run_set),
                "success_rate": _rate(ok, ok + bad),
                "cost_usd": round(agent_cost.get(aid, 0.0), 4),
                "tool_calls": calls,
                "tool_errors": errors,
                "tool_error_rate": _rate(errors, calls),
            }
        )
    per_agent.sort(key=lambda x: (-x["cost_usd"], x["name"]))

    # One row per day of the window (empty days included, so the chart has no gaps).
    by_day: dict[str, dict[str, Any]] = {}
    for i in range(days, -1, -1):
        d = (now - timedelta(days=i)).date().isoformat()
        by_day[d] = {"date": d, "runs": 0, "failed": 0, "cost_usd": 0.0}
    for r in runs:
        d = _aware(r.started_at).date().isoformat()
        if d in by_day:
            by_day[d]["runs"] += 1
            by_day[d]["failed"] += 1 if r.status in FAILED else 0
            by_day[d]["cost_usd"] = round(by_day[d]["cost_usd"] + (r.cost_usd or 0), 6)

    tools = sorted(
        ({"tool": k, "calls": v[0], "errors": v[1], "error_rate": _rate(v[1], v[0])} for k, v in tool_names.items()),
        key=lambda x: (-x["errors"], -x["calls"]),
    )
    total_done = sum(x["completed"] for x in per_room)
    total_failed = sum(x["failed"] for x in per_room)
    return {
        "days": days,
        "since": since.date().isoformat(),
        "totals": {
            "runs": len(runs),
            "success_rate": _rate(total_done, total_done + total_failed),
            "cost_usd": round(sum(r.cost_usd or 0 for r in runs), 4),
            "tool_calls": sum(v[0] for v in tools_room.values()),
            "tool_errors": sum(v[1] for v in tools_room.values()),
            "tasks_done": sum(x["tasks_done"] for x in per_room),
        },
        "rooms": per_room,
        "agents": per_agent,
        "daily": list(by_day.values()),
        "tools": tools[:20],
        "evals": eval_trends(db, list(rooms), since),
    }


def _point(er: EvalRun) -> dict[str, Any]:
    s = er.summary or {}
    done = s.get("done") or 0
    return {
        "eval_run_id": er.id,
        "at": er.finished_at or er.started_at,
        "pass_rate": _rate(s.get("passed") or 0, done),
        "avg_score": s.get("avg_score"),
        "cases": s.get("cases") or 0,
        "agent_versions": er.agent_versions or {},
    }


def regression(prev: dict[str, Any], last: dict[str, Any]) -> list[str]:
    """What got worse between two eval runs (empty = no regression)."""
    out = []
    if prev["pass_rate"] is not None and last["pass_rate"] is not None:
        if prev["pass_rate"] - last["pass_rate"] >= PASS_RATE_DROP:
            out.append(f"pass rate {prev['pass_rate']:.0%} → {last['pass_rate']:.0%}")
    if prev["avg_score"] is not None and last["avg_score"] is not None:
        if prev["avg_score"] - last["avg_score"] >= SCORE_DROP:
            out.append(f"average score {prev['avg_score']} → {last['avg_score']}")
    return out


def eval_trends(db: Session, room_ids: list[str], since: datetime) -> list[dict[str, Any]]:
    sets = db.scalars(select(EvalSet).where(EvalSet.room_id.in_(room_ids or [""]))).all()
    out = []
    for s in sets:
        runs = db.scalars(
            select(EvalRun).where(EvalRun.set_id == s.id, EvalRun.status == "completed").order_by(EvalRun.started_at)
        ).all()
        points = [_point(r) for r in runs]
        recent = [p for p in points if _aware(p["at"]) and _aware(p["at"]) >= since] or points[-1:]
        worse = regression(points[-2], points[-1]) if len(points) >= 2 else []
        out.append(
            {
                "set_id": s.id,
                "name": s.name,
                "room_id": s.room_id,
                "points": recent[-30:],
                "regression": worse,
            }
        )
    return out


def floors(db: Session, visible_rooms: set[str], manage: bool) -> list[dict[str, Any]]:
    rooms_by_floor: dict[str, int] = defaultdict(int)
    for room in db.scalars(select(Room).where(Room.floor_id.is_not(None))):
        if room.id in visible_rooms:
            rooms_by_floor[room.floor_id] += 1
    out = []
    for f in db.scalars(select(Floor).order_by(Floor.position)):
        if not manage and not rooms_by_floor.get(f.id):
            continue
        spent = floor_month_cost(db, f.id)
        out.append(
            {
                "floor_id": f.id,
                "name": f.name,
                "rooms": rooms_by_floor.get(f.id, 0),
                "budget_usd": f.budget_usd,
                "spent_month_usd": round(spent, 4),
                "share": _rate(int(spent * 10000), int(f.budget_usd * 10000)) if f.budget_usd else None,
            }
        )
    return out


def month_start(today: date | None = None) -> date:
    today = today or datetime.now(UTC).date()
    return today.replace(day=1)
