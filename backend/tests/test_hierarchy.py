from .conftest import finished, make_room, run_message

DELEGATOR = {"name": "Boss", "tools": [{"name": "delegate_to_room"}]}


def put_room(client, room, **changes):
    return client.put(f"/api/rooms/{room['id']}", json={**room, **changes})


def test_tree_rules(client):
    a = make_room(client, name="A")
    b = make_room(client, name="B", parent_room_id=a["id"])
    c = make_room(client, name="C", parent_room_id=b["id"])
    assert b["parent_room_id"] == a["id"]
    # No cycles: A cannot move under its own grandchild, nor under itself.
    assert put_room(client, a, parent_room_id=c["id"]).status_code == 400
    assert put_room(client, a, parent_room_id=a["id"]).status_code == 400
    assert put_room(client, c, parent_room_id="nope").status_code == 400
    # Deleting a parent keeps the children as top-level rooms.
    client.delete(f"/api/rooms/{b['id']}")
    assert client.get(f"/api/rooms/{c['id']}").json()["parent_room_id"] is None


def test_tool_only_offered_with_children(client):
    meta = client.get("/api/meta").json()
    assert "delegate_to_room" in [t["name"] for t in meta["tools"]]
    lonely = make_room(client, strategy="single", lead=DELEGATOR)
    _, _, events = run_message(client, lonely["id"], "Zkus delegovat")
    assert finished(events)["status"] == "completed"
    assert not any(e["type"] == "tool_call" for e in events)  # no sub-rooms → the tool is not offered


def test_delegate_to_child_room(client):
    parent = make_room(client, name="Centrála", strategy="single", lead=DELEGATOR)
    child = make_room(
        client,
        name="Pobočka",
        strategy="single",
        parent_room_id=parent["id"],
        lead={"name": "Worker", "tools": [{"name": "write_file", "require_approval": False}]},
    )
    _, run_id, events = run_message(client, parent["id"], "Připrav podklady")
    done = finished(events)
    assert done["status"] == "completed"
    started = next(e for e in events if e["type"] == "subrun_started")["data"]
    assert started["room_id"] == child["id"] and started["room_name"] == "Pobočka"
    sub_done = next(e for e in events if e["type"] == "subrun_finished")["data"]
    assert sub_done["status"] == "completed"
    result = next(e for e in events if e["type"] == "tool_result")["data"]
    assert not result["is_error"] and "demo-notes.md" in result["content"]

    # The child run lives in its own conversation in the sub-room and points back to the parent.
    convs = client.get(f"/api/rooms/{child['id']}/conversations").json()
    assert len(convs) == 1 and convs[0]["title"].startswith("↳ Centrála")
    sub = client.get(f"/api/runs/{started['run_id']}").json()["run"]
    assert sub["parent_run_id"] == run_id and sub["room_id"] == child["id"]


def test_child_cannot_delegate_upwards(client):
    parent = make_room(client, name="Top", strategy="single")
    child = make_room(client, name="Down", strategy="single", parent_room_id=parent["id"], lead=DELEGATOR)
    _, _, events = run_message(client, child["id"], "Pošli to nahoru")
    assert not any(e["type"] == "subrun_started" for e in events)
