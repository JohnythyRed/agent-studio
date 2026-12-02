from app.engine.routing import adapt_history
from app.providers.base import ChatMessage, ToolCall, ToolResult

from .conftest import finished, make_room, run_message


def roles(events):
    return [(e["data"]["model"], e["data"]["role"]) for e in events if e["type"] == "llm_call"]


def test_cheap_model_for_tool_steps_main_model_answers(client):
    room = make_room(
        client,
        strategy="single",
        lead={
            "name": "Saver",
            "tools": [{"name": "list_files"}],
            "routing": {"cheap": {"provider": "mock", "model": "demo-cheap"}},
        },
    )
    _, run_id, events = run_message(client, room["id"], "Co je ve složce?")
    assert finished(events)["status"] == "completed"
    # main calls the tool, the cheap model would answer -> dropped, the main model answers.
    assert roles(events) == [("demo", "main"), ("demo-cheap", "cheap"), ("demo", "main")]
    usage = client.get(f"/api/runs/{run_id}/usage").json()
    assert {r["role"]: r["calls"] for r in usage["by_role"]} == {"main": 2, "cheap": 1}
    assert {r["model"] for r in usage["by_model"]} == {"demo", "demo-cheap"}
    assert usage["by_agent"][0]["agent_name"] == "Saver" and usage["by_agent"][0]["calls"] == 3


def test_strong_model_after_half_of_the_steps(client):
    room = make_room(
        client,
        strategy="single",
        lead={
            "name": "Climber",
            "max_steps": 2,
            "tools": [{"name": "list_files"}],
            "routing": {"strong": {"provider": "mock", "model": "demo-strong", "steps_ratio": 0.5, "tool_errors": 0}},
        },
    )
    _, _, events = run_message(client, room["id"], "Co je ve složce?")
    assert roles(events) == [("demo", "main"), ("demo-strong", "strong")]
    switch = next(e for e in events if e["type"] == "model_switch")["data"]
    assert switch["model"] == "demo-strong" and "step limit" in switch["reason"]


def test_strong_model_when_critic_rejects(client):
    room = make_room(
        client,
        strategy="single",
        lead={
            "name": "Writer",
            "routing": {"strong": {"provider": "mock", "model": "demo-strong", "steps_ratio": 0, "on_review": True}},
        },
        members=[{"name": "Critic"}],
    )
    critic = room["members"][0]
    room = client.put(
        f"/api/rooms/{room['id']}",
        json={**room, "config": {"review": {"enabled": True, "critic_agent_id": critic["id"], "max_rounds": 2}}},
    ).json()
    _, _, events = run_message(client, room["id"], "Napiš slogan")
    writer = [m for (m, r) in roles(events) if m != "demo" or r != "main"]
    assert "demo-strong" in writer  # the revision after the rejection uses the stronger model


def test_routing_validation_and_copy(client):
    room = make_room(client, strategy="single")
    agent = room["lead"]
    bad = {**agent, "routing": {"cheap": {"provider": "nope", "model": "x"}}}
    assert client.put(f"/api/agents/{agent['id']}", json=bad).status_code == 400
    other = make_room(client, name="Other")
    key = client.post(
        "/api/credentials",
        json={"provider": "openai", "label": "k", "secret": "sk-test-123456", "room_id": other["id"]},
    ).json()
    foreign = {**agent, "routing": {"strong": {"provider": "openai", "model": "gpt-5", "credential_id": key["id"]}}}
    assert client.put(f"/api/agents/{agent['id']}", json=foreign).status_code == 400  # key of another room
    ok = {**agent, "routing": {"strong": {"provider": "openai", "model": "gpt-5"}}}
    saved = client.put(f"/api/agents/{agent['id']}", json=ok).json()
    assert saved["routing"]["strong"]["model"] == "gpt-5" and saved["routing"]["cheap"] is None
    copy = client.post(f"/api/agents/{agent['id']}/copy", json={"room_id": other["id"]}).json()
    assert copy["routing"]["strong"]["model"] == "gpt-5"


def test_limit_warnings(client):
    room = make_room(client, strategy="single", lead={"name": "Bot"})
    _, _, events = run_message(client, room["id"], "Ahoj")
    used = finished(events)["input_tokens"] + finished(events)["output_tokens"]
    room = client.put(f"/api/rooms/{room['id']}", json={**room, "limits": {"max_tokens": int(used * 1.1)}}).json()
    _, _, events = run_message(client, room["id"], "Ahoj")
    assert finished(events)["status"] == "completed"
    warnings = [e["data"]["text"] for e in events if e["type"] == "notice" and e["data"].get("kind") == "limit_warning"]
    assert len(warnings) == 1 and "tokens" in warnings[0]

    month = client.get("/api/usage").json()["month"]["tokens"]
    try:
        client.put("/api/settings", json={"limits": {"monthly_tokens": int(month / 0.9) + 1}})
        client.put(f"/api/rooms/{room['id']}", json={**room, "limits": {}})
        _, _, events = run_message(client, room["id"], "Ahoj")
        texts = [e["data"]["text"] for e in events if e["type"] == "notice"]
        assert any("monthly limit" in t for t in texts)
    finally:
        client.put("/api/settings", json={"limits": {}})
    usage = client.get("/api/usage").json()
    assert usage["by_agent"] and usage["by_model"] and usage["by_role"]


def test_adapt_history_turns_foreign_tool_rounds_into_text():
    msgs = [
        ChatMessage(role="user", text="Task"),
        ChatMessage(
            role="assistant",
            text="Checking",
            tool_calls=[ToolCall(id="toolu_1", name="list_files", arguments={"path": "."})],
            raw={"provider": "anthropic", "data": [{"type": "thinking"}]},
            origin="anthropic:claude-opus-5-5",
        ),
        ChatMessage(role="tool", tool_results=[ToolResult("toolu_1", "list_files", "a.txt")]),
    ]
    same = adapt_history(msgs, "anthropic:claude-opus-5-5")
    assert same[1].raw and same[1].tool_calls and same[2].role == "tool"
    other = adapt_history(msgs, "openai:gpt-5-mini")
    assert [m.role for m in other] == ["user", "assistant", "user"]
    assert other[1].raw is None and not other[1].tool_calls and "list_files" in other[1].text
    assert "a.txt" in other[2].text


def test_model_errors_are_retried_then_the_strong_model_takes_over(client, monkeypatch):
    from app.engine import agent_loop
    from app.plugins import PROVIDERS
    from app.providers.base import ProviderError

    monkeypatch.setattr(agent_loop, "RETRY_DELAY", 0)
    mock = PROVIDERS["mock"]
    original = mock.chat
    failures = {"demo-flaky": 1, "demo-broken": 99}

    async def flaky(req, cb):
        if failures.get(req.model, 0) > 0:
            failures[req.model] -= 1
            raise ProviderError("OpenAI-compatible: invalid literal for int() with base 10: 'output_parse_failed'")
        return await original(req, cb)

    monkeypatch.setattr(mock, "chat", flaky)
    room = make_room(client, strategy="single", lead={"name": "Flaky", "model": "demo-flaky"})
    _, _, events = run_message(client, room["id"], "Ahoj")
    assert finished(events)["status"] == "completed"  # one failure, then the retry works
    assert any("trying again (1/2)" in (e["data"].get("text") or "") for e in events if e["type"] == "notice")

    room = make_room(
        client,
        strategy="single",
        name="Rozbitý",
        lead={
            "name": "Broken",
            "model": "demo-broken",
            "routing": {"strong": {"provider": "mock", "model": "demo", "tool_errors": 0}},
        },
    )
    _, _, events = run_message(client, room["id"], "Ahoj")
    assert finished(events)["status"] == "completed"
    switch = next(e for e in events if e["type"] == "model_switch")["data"]
    assert switch["reason_code"] == "model_error" and roles(events)[-1] == ("demo", "strong")
