from app.engine.review import parse_verdict

from .conftest import finished, make_room, run_message


def reviews(events):
    return [e["data"] for e in events if e["type"] == "review"]


def setup_room(client, **review):
    room = make_room(client, strategy="manager", lead={"name": "Manager"}, members=[{"name": "Writer"}])
    r = client.post(f"/api/rooms/{room['id']}/critic/generate", json={"brief": "Marketingové texty pro pekárnu"})
    assert r.status_code == 201, r.text
    data = r.json()
    room = data["room"]
    assert room["config"]["review"]["critic_agent_id"] == data["agent_id"]
    critic = client.get(f"/api/agents/{data['agent_id']}").json()
    assert critic["room_id"] == room["id"] and "pekárnu" in critic["system_prompt"]
    if review:
        config = {**room["config"], "review": {**room["config"]["review"], **review}}
        room = client.put(f"/api/rooms/{room['id']}", json={**room, "config": config}).json()
    return room, data["agent_id"]


def test_critic_rejects_then_accepts_revision(client):
    room, critic_id = setup_room(client)
    _, _, events = run_message(client, room["id"], "Napiš slogan pro pekárnu")
    assert finished(events)["status"] == "completed"
    rv = reviews(events)
    assert [(r["round"], r["passed"], r["accepted"]) for r in rv] == [(1, False, False), (2, True, True)]
    assert rv[0]["feedback"] and rv[1]["final"]
    # The critic only reviews: the manager never delegates to it.
    delegated = [e["agent_id"] for e in events if e["type"] == "agent_started" and e["data"].get("parent_span")]
    assert critic_id not in delegated
    # The team ran twice (original + one revision).
    lead_runs = [e for e in events if e["type"] == "agent_started" and not e["data"].get("parent_span")]
    assert len([e for e in lead_runs if e["agent_id"] != critic_id]) == 2


def test_max_rounds_stops_with_warning(client):
    room, _ = setup_room(client, min_rounds=1, max_rounds=1)
    _, _, events = run_message(client, room["id"], "Napiš slogan")
    rv = reviews(events)
    assert len(rv) == 1 and not rv[0]["accepted"] and rv[0]["final"]
    assert any(e["type"] == "notice" and "did not accept" in e["data"]["text"] for e in events)
    assert finished(events)["answer"]


def test_min_rounds_forces_more_reviews(client):
    room, _ = setup_room(client, min_rounds=3, max_rounds=5)
    _, _, events = run_message(client, room["id"], "Napiš slogan")
    assert [(r["round"], r["accepted"]) for r in reviews(events)] == [(1, False), (2, False), (3, True)]


def test_disabled_review_and_deleted_critic(client):
    room, critic_id = setup_room(client, enabled=False)
    _, _, events = run_message(client, room["id"], "Napiš slogan")
    assert reviews(events) == []
    room, critic_id = setup_room(client)
    client.delete(f"/api/agents/{critic_id}")
    _, _, events = run_message(client, room["id"], "Napiš slogan")
    assert finished(events)["status"] == "completed" and reviews(events) == []


def test_parse_verdict():
    text = 'Checked.\n```json\n{"pass": false, "score": 4, "feedback": "Fix {braces}"}\n```'
    assert parse_verdict(text) == {"passed": False, "score": 4.0, "feedback": "Fix {braces}"}
    assert parse_verdict('{"pass": "true", "score": 9}')["passed"] is True
    assert parse_verdict("no json here")["passed"] is False
