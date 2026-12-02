from .conftest import finished, make_room, run_message


def test_agent_asks_the_user_and_gets_the_answer(client):
    room = make_room(client, strategy="single", lead={"name": "Asker", "tools": [{"name": "ask_user"}]})

    def answer(event, run_id):
        if event["type"] == "question_asked":
            assert event["data"]["options"] == ["Stručně", "Podrobně"]
            r = client.post(f"/api/runs/{run_id}/questions/{event['data']['question_id']}", json={"answer": "Podrobně"})
            assert r.status_code == 200

    _, run_id, events = run_message(client, room["id"], "Napiš shrnutí", on_event=answer)
    assert any(e["type"] == "question_answered" and e["data"]["answer"] == "Podrobně" for e in events)
    result = next(e for e in events if e["type"] == "tool_result")
    assert result["data"]["content"] == "The user answered: Podrobně"
    assert finished(events)["status"] == "completed"
    assert client.post(f"/api/runs/{run_id}/questions/nope", json={"answer": "x"}).status_code == 404
