import time

from .conftest import make_room, run_message


def wait(client, run_id):
    for _ in range(200):
        run = client.get(f"/api/runs/{run_id}").json()["run"]
        if run["status"] != "running":
            return run
        time.sleep(0.05)
    raise AssertionError("run did not finish")


def test_rating(client):
    room = make_room(client, strategy="single", lead={"name": "Bot"})
    _, run_id, _ = run_message(client, room["id"], "Ahoj")
    r = client.put(f"/api/runs/{run_id}/rating", json={"rating": 4, "comment": " Dobré "}).json()
    assert r["rating"] == 4 and r["rating_comment"] == "Dobré"
    assert client.put(f"/api/runs/{run_id}/rating", json={"rating": 6}).status_code == 422
    assert client.put(f"/api/runs/{run_id}/rating", json={"rating": None}).json()["rating"] is None


def test_rerun_keeps_context_and_compare(client):
    room = make_room(client, strategy="single", lead={"name": "Bot"})
    conv, first, _ = run_message(client, room["id"], "První otázka")
    r = client.post(f"/api/conversations/{conv['id']}/messages", json={"text": "Druhá otázka"})
    second = r.json()["run_id"]
    wait(client, second)

    res = client.post(f"/api/runs/{second}/rerun")
    assert res.status_code == 202, res.text
    again = res.json()
    run = wait(client, again["run_id"])
    assert run["rerun_of"] == second and run["status"] == "completed"
    copy = client.get(f"/api/conversations/{again['conversation_id']}").json()
    assert copy["conversation"]["title"].startswith("↻")
    # Earlier messages are copied as context; the repeated question comes last.
    assert [m["content"] for m in copy["messages"] if m["role"] == "user"] == ["První otázka", "Druhá otázka"]
    assert len(copy["runs"]) == 1

    client.put(f"/api/runs/{second}/rating", json={"rating": 2})
    data = client.get(f"/api/compare?ids={second},{again['run_id']},missing,{second}").json()
    assert [d["run"]["id"] for d in data] == [second, again["run_id"]]
    assert data[0]["question"] == "Druhá otázka" and data[0]["answer"] and data[0]["run"]["rating"] == 2
    assert data[0]["room"]["name"] == room["name"] and data[0]["duration_s"] is not None
    assert data[0]["by_model"][0]["model"] == "demo" and data[0]["by_agent"][0]["agent_name"] == "Bot"
