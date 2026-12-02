from tester import (
    report,
    scenarios,  # noqa: F401  (registers the groups)
)

RUN = {
    "id": "r1",
    "target": "http://studio",
    "user": "admin",
    "status": "completed",
    "started_at": "2026-10-25T10:00:00+00:00",
    "finished_at": "2026-10-25T10:01:00+00:00",
    "app_version": "1",
    "results": [
        {
            "scenario": "smoke.health",
            "group": "smoke",
            "status": "passed",
            "message": "",
            "duration": 0.5,
            "log": [],
            "requests": [{"method": "GET", "path": "/api/health", "status": 200, "ms": 4}],
        },
        {
            "scenario": "tasks.flow",
            "group": "tasks",
            "status": "failed",
            "message": "the task reached 'review'",
            "duration": 2.0,
            "log": [],
            "requests": [
                {"method": "GET", "path": "/api/tasks/0123456789abcdef0123456789abcdef", "status": 200, "ms": 10},
                {"method": "GET", "path": "/api/tasks/fedcba9876543210fedcba9876543210?x=1", "status": 500, "ms": 30},
            ],
        },
    ],
}


def test_report_groups_endpoints_and_csv():
    r = report.build(RUN, "cs")
    assert r["summary"] == {
        "passed": 1,
        "failed": 1,
        "error": 0,
        "skipped": 0,
        "scenarios": 2,
        "calls": 3,
        "endpoints": 2,
    }
    tasks = next(g for g in r["groups"] if g["group"] == "tasks")
    assert tasks["failed"] == 1 and tasks["calls"] == 2 and tasks["title"] == "Tabule úkolů"
    ep = next(e for e in r["endpoints"] if e["endpoint"] == "/api/tasks/{id}")
    assert (
        ep["calls"] == 2 and ep["server_error"] == 1 and ep["avg_ms"] == 20 and ep["statuses"] == {"200": 1, "500": 1}
    )
    csv_text = report.to_csv(r, "calls")
    assert csv_text.startswith("﻿group;scenario;") and "/api/tasks/{id}" in csv_text
    assert len(csv_text.strip().splitlines()) == 4
    assert "200×1, 500×1" in report.to_csv(r, "endpoints", ",")
