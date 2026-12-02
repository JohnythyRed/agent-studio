"""Test sets of rooms: editors define them, anyone who may use the room can run them."""

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..access import Principal
from ..db import get_db
from ..evals import case_out, eval_manager, summarize, validate_checks
from ..models import EvalCase, EvalResult, EvalRun, EvalSet, User
from ..names import ensure_unique
from ..plugins import PROVIDERS
from .auth import current, require_auth
from .guards import room_for

router = APIRouter(prefix="/api", tags=["evals"], dependencies=[Depends(require_auth)])


class CaseIn(BaseModel):
    id: str | None = None
    name: str = Field("", max_length=200)
    input: str = Field(min_length=1, max_length=100_000)
    expected: str = Field("", max_length=100_000)
    criteria: str = Field("", max_length=20_000)
    checks: list[dict] = []


class EvalSetIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    judge: dict = {}
    pass_score: float = Field(7.0, ge=0, le=10)
    cases: list[CaseIn] = Field(default=[], max_length=500)


class EvalRunIn(BaseModel):
    auto_approve: bool = False


def _set_out(s: EvalSet, with_cases: bool = True) -> dict:
    out = {
        "id": s.id,
        "room_id": s.room_id,
        "name": s.name,
        "description": s.description,
        "judge": s.judge or {},
        "pass_score": s.pass_score,
        "case_count": len(s.cases),
        "created_at": s.created_at,
        "updated_at": s.updated_at,
    }
    if with_cases:
        out["cases"] = [case_out(c) for c in s.cases]
    return out


def _run_out(er: EvalRun, db: Session, with_results: bool = False) -> dict:
    user = db.get(User, er.user_id) if er.user_id else None
    out = {
        "id": er.id,
        "set_id": er.set_id,
        "room_id": er.room_id,
        "status": er.status,
        "auto_approve": er.auto_approve,
        "summary": er.summary or summarize(er.results),
        "agent_versions": er.agent_versions,
        "error": er.error,
        "user": (user.display_name or user.username) if user else None,
        "started_at": er.started_at,
        "finished_at": er.finished_at,
    }
    if with_results:
        out["results"] = [
            {
                "id": r.id,
                "case_id": r.case_id,
                "case_name": r.case_name,
                "position": r.position,
                "status": r.status,
                "passed": r.passed,
                "score": r.score,
                "checks": r.checks or [],
                "feedback": r.feedback,
                "answer": r.answer,
                "run_id": r.run_id,
                "conversation_id": r.conversation_id,
                "cost_usd": r.cost_usd,
                "duration_s": r.duration_s,
            }
            for r in er.results
        ]
    return out


def _get_set(db: Session, p: Principal, set_id: str, level: str = "view") -> EvalSet:
    s = db.get(EvalSet, set_id)
    if s is None or not p.can("rooms", "view", s.room_id):
        raise HTTPException(404, "Test set not found")
    p.require("rooms", level, s.room_id)
    return s


def _get_run(db: Session, p: Principal, run_id: str) -> EvalRun:
    er = db.get(EvalRun, run_id)
    if er is None or not p.can("rooms", "use", er.room_id):
        raise HTTPException(404, "Eval run not found")
    return er


def _apply(s: EvalSet, body: EvalSetIn) -> None:
    judge = {k: body.judge.get(k) for k in ("provider", "model", "credential_id") if body.judge.get(k)}
    if judge and (judge.get("provider") not in PROVIDERS or not judge.get("model")):
        raise HTTPException(400, "Choose a known provider and a model for the judge")
    s.name, s.description, s.judge, s.pass_score = body.name, body.description, judge, body.pass_score
    existing = {c.id: c for c in s.cases}
    cases = []
    for i, item in enumerate(body.cases):
        try:
            checks = validate_checks(item.checks)
        except ValueError as exc:
            raise HTTPException(400, f"Case {i + 1}: {exc}") from exc
        case = existing.get(item.id or "") or EvalCase()
        case.position, case.name, case.input = i, item.name, item.input
        case.expected, case.criteria, case.checks = item.expected, item.criteria, checks
        cases.append(case)
    s.cases = cases


@router.get("/rooms/{room_id}/evals")
def list_sets(room_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    room_for(db, p, room_id)
    sets = db.scalars(select(EvalSet).where(EvalSet.room_id == room_id).order_by(EvalSet.created_at)).all()
    out = []
    for s in sets:
        last = db.scalar(select(EvalRun).where(EvalRun.set_id == s.id).order_by(EvalRun.started_at.desc()).limit(1))
        out.append({**_set_out(s, with_cases=False), "last_run": _run_out(last, db) if last else None})
    return out


@router.post("/rooms/{room_id}/evals", status_code=201)
def create_set(room_id: str, body: EvalSetIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    room_for(db, p, room_id, "edit")
    ensure_unique(db, EvalSet.name, body.name, EvalSet.room_id == room_id, what="test set in this room")
    s = EvalSet(room_id=room_id, user_id=p.user_id)
    _apply(s, body)
    db.add(s)
    db.commit()
    return _set_out(s)


@router.get("/evals/{set_id}")
def get_set(set_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    return _set_out(_get_set(db, p, set_id))


@router.put("/evals/{set_id}")
def update_set(set_id: str, body: EvalSetIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    s = _get_set(db, p, set_id, "edit")
    ensure_unique(
        db, EvalSet.name, body.name, EvalSet.room_id == s.room_id, exclude_id=s.id, what="test set in this room"
    )
    _apply(s, body)
    db.commit()
    return _set_out(s)


@router.delete("/evals/{set_id}", status_code=204)
def delete_set(set_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    s = _get_set(db, p, set_id, "edit")
    if db.scalar(select(EvalRun).where(EvalRun.set_id == set_id, EvalRun.status == "running")):
        raise HTTPException(409, "Stop the running evaluation first")
    db.delete(s)
    db.commit()


@router.post("/evals/{set_id}/runs", status_code=202)
async def start_run(set_id: str, body: EvalRunIn, p: Principal = Depends(current), db: Session = Depends(get_db)):
    s = _get_set(db, p, set_id, "use")
    if not s.cases:
        raise HTTPException(400, "The test set has no cases")
    if db.scalar(select(EvalRun).where(EvalRun.set_id == set_id, EvalRun.status == "running")):
        raise HTTPException(409, "This test set is already running")
    er = EvalRun(set_id=s.id, room_id=s.room_id, user_id=p.user_id, auto_approve=body.auto_approve)
    er.results = [EvalResult(case_id=c.id, case_name=c.name, position=i) for i, c in enumerate(s.cases)]
    er.summary = summarize(er.results)
    db.add(er)
    db.commit()
    eval_manager.start(er.id)
    return _run_out(er, db)


@router.get("/evals/{set_id}/runs")
def list_runs(set_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    s = _get_set(db, p, set_id, "use")
    runs = db.scalars(select(EvalRun).where(EvalRun.set_id == s.id).order_by(EvalRun.started_at.desc()).limit(50))
    return [_run_out(er, db) for er in runs]


@router.get("/eval-runs/{run_id}")
def get_run(run_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    return _run_out(_get_run(db, p, run_id), db, with_results=True)


@router.post("/eval-runs/{run_id}/cancel")
def cancel_run(run_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    er = _get_run(db, p, run_id)
    if not eval_manager.cancel(er.id) and er.status == "running":
        # The process was restarted meanwhile: just close it.
        er.status, er.error, er.finished_at = "cancelled", "Interrupted", datetime.now(UTC)
        db.commit()
    return {"ok": True}
