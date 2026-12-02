from .conftest import make_room, make_user, rule, run_message


def _room(client, name):
    tools = [{"name": "write_file", "require_approval": True}]
    return make_room(client, name=name, strategy="single", lead={"name": "Zapisovatel", "tools": tools})


def test_bulk_decisions_and_rule_from_pending(client):
    room = _room(client, "Schvalovna")
    _, outsider = make_user(client, [rule("rooms", "view", [room["id"]])])
    seen = {}

    def on_event(event, run_id):
        if event["type"] == "approval_required" and "first" not in seen:
            item = next(i for i in client.get("/api/pending").json()["items"] if i["run_id"] == run_id)
            seen["first"] = item
            ref = {"run_id": run_id, "id": item["id"]}
            # Someone who may only view the room cannot decide; an unknown id fails on its own.
            assert outsider.post("/api/approvals/bulk", json={"items": [ref], "approved": True}).json()["done"] == []
            bad = {"run_id": run_id, "id": "nope"}
            r = client.post("/api/approvals/bulk", json={"items": [ref, bad], "approved": True}).json()
            assert r["done"] == [item["id"]] and r["failed"][0]["id"] == "nope"

    run_message(client, room["id"], "Zapiš poznámku", on_event=on_event)
    assert seen["first"]["agent_id"]

    # "Always approve" for the room: the next run writes without asking.
    assert outsider.post(f"/api/rooms/{room['id']}/approval-rules", json={"tool": "write_file"}).status_code == 403
    r = client.post(f"/api/rooms/{room['id']}/approval-rules", json={"tool": "write_file"})
    assert r.status_code == 201
    rules = r.json()["rules"]
    assert rules[0]["tool"] == "write_file" and rules[0]["agent_id"] is None and rules[0]["created_by_name"]
    # Adding it again does not duplicate it.
    assert len(client.post(f"/api/rooms/{room['id']}/approval-rules", json={"tool": "write_file"}).json()["rules"]) == 1

    _, _, events = run_message(client, room["id"], "Zapiš další poznámku")
    types = [e["type"] for e in events]
    assert "approval_required" not in types and "approval_auto" in types

    # Saving the room keeps the rules (they change only through their endpoints).
    full = client.get(f"/api/rooms/{room['id']}").json()
    body = {k: full[k] for k in ("name", "description", "strategy", "limits", "approvals_enabled", "kb_ids")}
    body["config"] = {"approval_rules": []}
    assert client.put(f"/api/rooms/{room['id']}", json=body).status_code == 200
    overview = [o for o in client.get("/api/approval-rules").json() if o["room_id"] == room["id"]]
    assert len(overview) == 1 and overview[0]["can_edit"]
    # Someone who only views the room sees its rules but cannot change them; other rooms stay hidden.
    theirs = outsider.get("/api/approval-rules").json()
    assert [o["room_id"] for o in theirs] == [room["id"]] and theirs[0]["can_edit"] is False
    # Rules are not part of an export.
    assert "approval_rules" not in client.get(f"/api/rooms/{room['id']}/export").json()["room"]["config"]

    rule_id = overview[0]["rules"][0]["id"]
    assert client.delete(f"/api/rooms/{room['id']}/approval-rules/{rule_id}").json()["rules"] == []
    assert client.delete(f"/api/rooms/{room['id']}/approval-rules/{rule_id}").status_code == 404
    _, _, events = run_message(
        client,
        room["id"],
        "Zapiš třetí poznámku",
        on_event=lambda e, run_id: (
            e["type"] == "approval_required"
            and client.post(f"/api/runs/{run_id}/approvals/{e['data']['approval_id']}", json={"approved": False})
        ),
    )
    assert "approval_required" in [e["type"] for e in events]


def test_rule_approves_what_waits_and_is_per_agent(client):
    room = _room(client, "Schvalovna 2")
    other = _room(client, "Jiný pokoj")
    lead_id = room["lead_agent_id"]
    r = client.post(f"/api/rooms/{room['id']}/approval-rules", json={"tool": "write_file", "agent_id": "x"})
    assert r.status_code == 400
    r = client.post(
        f"/api/rooms/{room['id']}/approval-rules", json={"tool": "write_file", "agent_id": other["lead_agent_id"]}
    )
    assert r.status_code == 400  # an agent of another room
    seen = {}

    def on_event(event, run_id):
        if event["type"] == "approval_required":
            r = client.post(
                f"/api/rooms/{room['id']}/approval-rules",
                json={"tool": "write_file", "agent_id": lead_id, "approve_pending": True},
            )
            seen["approved"] = r.json()["approved"]

    _, _, events = run_message(client, room["id"], "Zapiš poznámku", on_event=on_event)
    assert seen["approved"] == 1
    assert any(e["type"] == "approval_resolved" and e["data"]["approved"] for e in events)
    # The other room still asks.
    _, _, events = run_message(
        client,
        other["id"],
        "Zapiš poznámku",
        on_event=lambda e, run_id: (
            e["type"] == "approval_required"
            and client.post(f"/api/runs/{run_id}/approvals/{e['data']['approval_id']}", json={"approved": True})
        ),
    )
    assert "approval_required" in [e["type"] for e in events]
