from .conftest import make_room, make_user, rule, run_message


def test_pending_overview(client):
    tools = [{"name": "write_file", "require_approval": True}]
    room = make_room(client, name="Čekárna", strategy="single", lead={"name": "Zapisovatel", "tools": tools})
    _, outsider = make_user(client, [rule("rooms", "view", [room["id"]])])
    seen = {}

    def on_event(event, run_id):
        if event["type"] == "approval_required":
            items = client.get("/api/pending").json()["items"]
            mine = [i for i in items if i["run_id"] == run_id]
            seen["item"] = mine[0] if mine else None
            seen["outsider"] = outsider.get("/api/pending").json()["items"]
            client.post(f"/api/runs/{run_id}/approvals/{mine[0]['id']}", json={"approved": True})

    run_message(client, room["id"], "Zapiš poznámku", on_event=on_event)
    item = seen["item"]
    assert item["kind"] == "approval" and item["tool"] == "write_file" and item["room_name"] == "Čekárna"
    assert item["agent"] == "Zapisovatel" and item["arguments"]["path"]
    assert seen["outsider"] == []  # only people who may use the room see (and answer) it
    assert client.get("/api/pending").json()["items"] == []
