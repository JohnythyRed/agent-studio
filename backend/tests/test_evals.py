import time

from .conftest import make_room, make_user, rule


def wait_eval(client, run_id, timeout=30):
    for _ in range(timeout * 20):
        data = client.get(f"/api/eval-runs/{run_id}").json()
        if data["status"] != "running":
            return data
        time.sleep(0.05)
    raise AssertionError("eval did not finish")


CASES = [
    {
        "name": "Pozdrav",
        "input": "Pozdrav zákazníka",
        "expected": "Zdvořilý pozdrav",
        "checks": [{"type": "contains", "value": "úkolu"}],
    },
    {"name": "Bez slova", "input": "Napiš větu", "checks": [{"type": "not_contains", "value": "demo"}]},
    {
        "name": "Cena",
        "input": "Kolik to stojí?",
        "checks": [{"type": "max_tokens", "value": 100000}, {"type": "regex", "value": "ujasnit\\s+cíl"}],
    },
]


def test_eval_set_run_and_results(client):
    room = make_room(client, name="Evals", strategy="single", lead={"name": "Bot"})
    bad = client.post(
        f"/api/rooms/{room['id']}/evals", json={"name": "x", "cases": [{"input": "a", "checks": [{"type": "nope"}]}]}
    )
    assert bad.status_code == 400
    s = client.post(f"/api/rooms/{room['id']}/evals", json={"name": "Základní sada", "cases": CASES}).json()
    assert len(s["cases"]) == 3

    started = client.post(f"/api/evals/{s['id']}/runs", json={}).json()
    assert started["status"] == "running"
    assert client.post(f"/api/evals/{s['id']}/runs", json={}).status_code in (202, 409)
    done = wait_eval(client, started["id"])
    assert done["status"] == "completed", done
    results = {r["case_name"]: r for r in done["results"]}
    assert results["Pozdrav"]["passed"] is True and results["Pozdrav"]["score"] == 8  # judged (has expected)
    assert results["Bez slova"]["passed"] is False  # the demo answer says "[Demo]"
    assert results["Bez slova"]["score"] is None  # no expected/criteria → no judge
    assert results["Cena"]["passed"] is True
    assert done["summary"]["passed"] == 2 and done["summary"]["failed"] == 1 and done["summary"]["cases"] == 3
    assert done["agent_versions"] and all(r["conversation_id"] for r in done["results"])
    # Each case ran in its own conversation, marked as an eval run.
    run = client.get(f"/api/runs/{results['Pozdrav']['run_id']}").json()["run"]
    assert run["trigger"]["kind"] == "eval"

    # Editing keeps case ids; history lists the run.
    updated = client.put(f"/api/evals/{s['id']}", json={"name": "Sada 2", "cases": s["cases"][:2]}).json()
    assert [c["id"] for c in updated["cases"]] == [c["id"] for c in s["cases"][:2]]
    assert client.get(f"/api/evals/{s['id']}/runs").json()[0]["id"] == started["id"]
    assert client.get(f"/api/rooms/{room['id']}/evals").json()[0]["last_run"]["id"] == started["id"]


def test_eval_permissions(client):
    room = make_room(client, name="EvalsGuard", strategy="single", lead={"name": "Bot"})
    s = client.post(f"/api/rooms/{room['id']}/evals", json={"name": "S", "cases": [{"input": "Ahoj"}]}).json()
    _, op = make_user(client, [rule("rooms", "use", [room["id"]])])
    assert op.put(f"/api/evals/{s['id']}", json={"name": "X", "cases": []}).status_code == 403
    started = op.post(f"/api/evals/{s['id']}/runs", json={})
    assert started.status_code == 202
    wait_eval(op, started.json()["id"])
    _, viewer = make_user(client, [rule("rooms", "view", [room["id"]])])
    assert viewer.get(f"/api/evals/{s['id']}").status_code == 200
    assert viewer.post(f"/api/evals/{s['id']}/runs", json={}).status_code == 403
    assert viewer.get(f"/api/eval-runs/{started.json()['id']}").status_code == 404
