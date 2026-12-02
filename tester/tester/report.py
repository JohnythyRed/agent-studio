"""Reports of a test run: by group (summary), every scenario, every API call and the endpoints they hit; CSV export."""

import csv
import io
import re
from typing import Any

from .framework import GROUPS

STATUSES = ("passed", "failed", "error", "skipped")
# Ids in paths become {id} so that calls to the same endpoint are counted together.
_ID = re.compile(r"/(?:[0-9a-f]{12,}|[0-9a-f]{8}-[0-9a-f-]{27,}|\d+|as_[\w-]+|AS-[A-Z0-9]+)(?=/|$)")


def endpoint(path: str) -> str:
    return _ID.sub("/{id}", path.split("?", 1)[0])


def _titles(lang: str) -> tuple[dict[str, str], dict[str, str]]:
    def pick(text: dict[str, str]) -> str:
        return text.get(lang) or text.get("en") or text.get("cs") or ""

    groups = {g.id: pick(g.title) for g in GROUPS.values()}
    scenarios = {s.id: pick(s.title) for g in GROUPS.values() for s in g.scenarios}
    return groups, scenarios


def build(run: dict[str, Any], lang: str = "cs") -> dict[str, Any]:
    group_names, scenario_names = _titles(lang)
    groups: dict[str, dict[str, Any]] = {}
    endpoints: dict[tuple[str, str], dict[str, Any]] = {}
    scenarios, calls = [], []
    for r in run["results"]:
        g = groups.setdefault(
            r["group"],
            {
                "group": r["group"],
                "title": group_names.get(r["group"], r["group"]),
                "scenarios": 0,
                "calls": 0,
                "duration": 0.0,
                **{s: 0 for s in STATUSES},
            },
        )
        g["scenarios"] += 1
        g["duration"] += r["duration"] or 0
        if r["status"] in STATUSES:
            g[r["status"]] += 1
        g["calls"] += len(r["requests"])
        scenarios.append(
            {
                "group": r["group"],
                "group_title": g["title"],
                "scenario": r["scenario"],
                "title": scenario_names.get(r["scenario"], r["scenario"]),
                "status": r["status"],
                "message": r["message"],
                "duration": round(r["duration"] or 0, 3),
                "calls": len(r["requests"]),
            }
        )
        for q in r["requests"]:
            ep = endpoint(q["path"])
            calls.append(
                {
                    "group": r["group"],
                    "scenario": r["scenario"],
                    "scenario_status": r["status"],
                    "method": q["method"],
                    "path": q["path"],
                    "endpoint": ep,
                    "status": q["status"],
                    "ms": q["ms"],
                }
            )
            e = endpoints.setdefault(
                (q["method"], ep),
                {
                    "method": q["method"],
                    "endpoint": ep,
                    "calls": 0,
                    "ok": 0,
                    "client_error": 0,
                    "server_error": 0,
                    "total_ms": 0,
                    "max_ms": 0,
                    "statuses": {},
                    "scenarios": set(),
                },
            )
            e["calls"] += 1
            e["total_ms"] += q["ms"]
            e["max_ms"] = max(e["max_ms"], q["ms"])
            code = int(q["status"])
            e["ok" if code < 400 else "client_error" if code < 500 else "server_error"] += 1
            e["statuses"][str(code)] = e["statuses"].get(str(code), 0) + 1
            e["scenarios"].add(r["scenario"])
    endpoint_rows = []
    for e in sorted(endpoints.values(), key=lambda x: (x["endpoint"], x["method"])):
        total = e.pop("total_ms")
        endpoint_rows.append({**e, "avg_ms": round(total / e["calls"]), "scenarios": sorted(e["scenarios"])})
    for g in groups.values():
        g["duration"] = round(g["duration"], 3)
    return {
        "run": {k: run[k] for k in ("id", "target", "user", "status", "started_at", "finished_at", "app_version")},
        "summary": {
            **{s: sum(g[s] for g in groups.values()) for s in STATUSES},
            "scenarios": len(scenarios),
            "calls": len(calls),
            "endpoints": len(endpoint_rows),
        },
        "groups": list(groups.values()),
        "scenarios": scenarios,
        "endpoints": endpoint_rows,
        "calls": calls,
    }


# kind -> (columns, row source); column headers stay technical (English) so that the files are easy to process.
KINDS = {
    "groups": ("group", "title", "scenarios", "passed", "failed", "error", "skipped", "calls", "duration"),
    "scenarios": ("group", "group_title", "scenario", "title", "status", "message", "duration", "calls"),
    "endpoints": (
        "method",
        "endpoint",
        "calls",
        "ok",
        "client_error",
        "server_error",
        "avg_ms",
        "max_ms",
        "statuses",
        "scenarios",
    ),
    "calls": ("group", "scenario", "scenario_status", "method", "path", "endpoint", "status", "ms"),
}


def to_csv(report: dict[str, Any], kind: str, delimiter: str = ";") -> str:
    """CSV with a UTF-8 BOM (Excel opens it with the right characters); ';' suits Czech Excel."""
    columns = KINDS[kind]
    out = io.StringIO()
    out.write("﻿")
    writer = csv.writer(out, delimiter=delimiter, lineterminator="\r\n")
    writer.writerow(columns)
    for row in report[kind]:
        values = []
        for c in columns:
            v = row.get(c, "")
            if isinstance(v, dict):
                v = ", ".join(f"{k}×{n}" for k, n in sorted(v.items()))
            elif isinstance(v, list):
                v = ", ".join(map(str, v))
            values.append(v)
        writer.writerow(values)
    return out.getvalue()
