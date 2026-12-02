from .conftest import finished, make_room, run_message


def team(client, names):
    room = make_room(
        client, name="WF", strategy="workflow", lead={"name": "Lead"}, members=[{"name": n} for n in names]
    )
    ids = {a["name"]: a["id"] for a in room["members"]}
    return room, ids


def put_workflow(client, room, nodes, edges):
    body = {**room, "strategy": "workflow", "config": {"workflow": {"nodes": nodes, "edges": edges}}}
    return client.put(f"/api/rooms/{room['id']}", json=body)


def n(nid, kind, **data):
    return {"id": nid, "type": kind, "data": data, "position": {"x": 0, "y": 0}}


def e(src, dst, branch=None):
    return {"id": f"{src}-{dst}", "source": src, "target": dst, "branch": branch}


def started(events):
    return [
        (ev["agent_name"], ev["data"].get("label"), ev["data"].get("task", ""))
        for ev in events
        if ev["type"] == "agent_started"
    ]


def test_validation(client):
    room, ids = team(client, ["A"])
    assert put_workflow(client, room, [n("s", "start")], []).status_code == 400  # no end
    loop = [n("s", "start"), n("a", "agent", agent_id=ids["A"]), n("b", "agent", agent_id=ids["A"]), n("x", "end")]
    assert put_workflow(client, room, loop, [e("s", "a"), e("a", "b"), e("b", "a"), e("b", "x")]).status_code == 400
    bad_agent = [n("s", "start"), n("a", "agent", agent_id="someone-else"), n("x", "end")]
    assert put_workflow(client, room, bad_agent, [e("s", "a"), e("a", "x")]).status_code == 400
    cond = [n("s", "start"), n("c", "condition", mode="contains", value="x"), n("x", "end")]
    assert put_workflow(client, room, cond, [e("s", "c"), e("c", "x")]).status_code == 400  # branch missing


def test_parallel_join(client):
    room, ids = team(client, ["Research", "Data", "Writer"])
    nodes = [
        n("s", "start"),
        n("r", "agent", agent_id=ids["Research"], label="Rešerše"),
        n("d", "agent", agent_id=ids["Data"], label="Data"),
        n("w", "agent", agent_id=ids["Writer"], label="Report", prompt="Spoj podklady:\n{{prev}}"),
        n("x", "end"),
    ]
    edges = [e("s", "r"), e("s", "d"), e("r", "w"), e("d", "w"), e("w", "x")]
    assert put_workflow(client, room, nodes, edges).status_code == 200
    _, _, events = run_message(client, room["id"], "Připrav analýzu trhu")
    done = finished(events)
    assert done["status"] == "completed", done
    names = [s[0] for s in started(events)]
    assert names.index("Writer") > names.index("Research") and names.index("Writer") > names.index("Data")
    writer_task = next(s[2] for s in started(events) if s[0] == "Writer")
    assert writer_task.count("[Demo]") == 2 and "Připrav analýzu trhu" in writer_task  # both inputs + context
    assert done["author_id"] == ids["Writer"]


def test_condition_branches(client):
    room, ids = team(client, ["A", "Yes", "No"])
    nodes = [
        n("s", "start"),
        n("a", "agent", agent_id=ids["A"]),
        n("c", "condition", mode="contains", value="úkolu", label="Obsahuje?"),
        n("y", "agent", agent_id=ids["Yes"]),
        n("no", "agent", agent_id=ids["No"]),
        n("x1", "end"),
        n("x2", "end"),
    ]
    edges = [e("s", "a"), e("a", "c"), e("c", "y", "true"), e("c", "no", "false"), e("y", "x1"), e("no", "x2")]
    assert put_workflow(client, room, nodes, edges).status_code == 200
    _, _, events = run_message(client, room["id"], "Napiš text")
    names = [s[0] for s in started(events)]
    assert "Yes" in names and "No" not in names
    assert finished(events)["author_id"] == ids["Yes"]


def test_approval_rejected_with_feedback(client):
    room, ids = team(client, ["Writer", "Fixer"])
    nodes = [
        n("s", "start"),
        n("w", "agent", agent_id=ids["Writer"]),
        n("ap", "approval", question="Je návrh v pořádku?", label="Kontrola"),
        n("f", "agent", agent_id=ids["Fixer"], prompt="Oprav podle poznámky: {{feedback}}\n\n{{prev}}"),
        n("ok", "end"),
        n("fixed", "end"),
    ]
    edges = [e("s", "w"), e("w", "ap"), e("ap", "ok", "true"), e("ap", "f", "false"), e("f", "fixed")]
    assert put_workflow(client, room, nodes, edges).status_code == 200

    def answer(event, run_id):
        if event["type"] == "question_asked":
            client.post(
                f"/api/runs/{run_id}/questions/{event['data']['question_id']}",
                json={"answer": "Přidej konkrétní čísla"},
            )

    _, _, events = run_message(client, room["id"], "Napiš nabídku", on_event=answer)
    assert finished(events)["status"] == "completed"
    fixer_task = next(s[2] for s in started(events) if s[0] == "Fixer")
    assert "Přidej konkrétní čísla" in fixer_task
