import os
from pathlib import Path

import pytest
from google.genai import types

from app.db import SessionLocal
from app.engine.runner import MissingCredential, resolve_credential
from app.models import Agent, Credential, Room
from app.pricing import cost_of, price_for
from app.providers import anthropic_provider, gemini_provider, openai_provider
from app.providers.anthropic_provider import supports_adaptive_thinking, supports_server_fallback
from app.providers.base import ChatMessage, ToolCall, ToolResult, Usage
from app.security import encrypt_secret
from app.tools.base import ToolError, safe_path


def _conversation(raw=None):
    return [
        ChatMessage(role="user", text="hi"),
        ChatMessage(
            role="assistant",
            text="checking",
            tool_calls=[ToolCall("c1", "list_files", {}), ToolCall("c2", "read_file", {"path": "a"})],
            raw=raw,
        ),
        ChatMessage(
            role="tool",
            tool_results=[ToolResult("c1", "list_files", "a"), ToolResult("c2", "read_file", "x", is_error=True)],
        ),
    ]


def test_anthropic_native_format():
    native = anthropic_provider.to_native(_conversation())
    assert [m["role"] for m in native] == ["user", "assistant", "user"]
    assert [b["type"] for b in native[1]["content"]] == ["text", "tool_use", "tool_use"]
    assert [b["tool_use_id"] for b in native[2]["content"]] == ["c1", "c2"]
    assert native[2]["content"][1]["is_error"] is True


def test_anthropic_echoes_raw_blocks_and_handles_fallback():
    raw_blocks = [
        {"type": "thinking", "thinking": "", "signature": "sig"},
        {"type": "text", "text": "partial"},
        {"type": "fallback"},
        {"type": "thinking", "thinking": "", "signature": "sig2"},
        {"type": "tool_use", "id": "c1", "name": "list_files", "input": {}},
    ]
    native = anthropic_provider.to_native(_conversation({"provider": "anthropic", "data": raw_blocks}))
    assert native[1]["content"] == [
        {"type": "text", "text": "partial"},
        {"type": "thinking", "thinking": "", "signature": "sig2"},
        {"type": "tool_use", "id": "c1", "name": "list_files", "input": {}},
    ]


def test_anthropic_model_capabilities():
    assert supports_adaptive_thinking("claude-opus-5-5")
    assert supports_adaptive_thinking("claude-sonnet-4-6")
    assert not supports_adaptive_thinking("claude-haiku-4-5")
    assert supports_server_fallback("claude-opus-5-5")
    assert supports_server_fallback("claude-sonnet-5-5")
    assert not supports_server_fallback("claude-haiku-5-5")
    assert not supports_server_fallback("claude-sonnet-5")


def test_openai_native_format():
    native = openai_provider.to_native("sys", _conversation())
    assert [m["role"] for m in native] == ["system", "user", "assistant", "tool", "tool"]
    assert native[2]["tool_calls"][1]["function"] == {"name": "read_file", "arguments": '{"path": "a"}'}
    assert native[4]["content"].startswith("ERROR:")


def test_gemini_keeps_thought_signature():
    part = types.Part(function_call=types.FunctionCall(name="list_files", args={}), thought_signature=b"\x01\x02")
    raw = {"provider": "gemini", "data": [part.model_dump(mode="json", exclude_none=True)]}
    native = gemini_provider.to_native(_conversation(raw))
    assert [c.role for c in native] == ["user", "model", "user"]
    assert native[1].parts[0].thought_signature == b"\x01\x02"
    responses = [p.function_response for p in native[2].parts]
    assert responses[1].response == {"error": "x"}


def test_gemini_merges_streamed_text():
    parts = [types.Part(text="Hel"), types.Part(text="lo"), types.Part(text="!", thought_signature=b"s")]
    merged = gemini_provider._merge_parts(parts)
    assert len(merged) == 1 and merged[0].text == "Hello!" and merged[0].thought_signature == b"s"


def test_safe_path(tmp_path: Path):
    assert safe_path(tmp_path, "a/b.txt") == (tmp_path / "a/b.txt").resolve()
    with pytest.raises(ToolError):
        safe_path(tmp_path, "../escape.txt")
    with pytest.raises(ToolError):
        safe_path(tmp_path, "/etc/passwd")


def test_pricing():
    assert price_for("claude-opus-5-5")["input"] == 4
    assert price_for("gpt-5-mini-2026-01-01")["input"] == 0.25  # longest prefix wins over gpt-5
    assert price_for("unknown-model") is None
    assert cost_of("claude-sonnet-5-5", Usage(input_tokens=1_000_000, output_tokens=100_000)) == pytest.approx(3.0)
    assert cost_of("x", Usage(), {"x": {"input": 1, "output": 1}}) == 0


def test_credential_resolution_order(client, monkeypatch):
    with SessionLocal() as db:
        room = Room(name="r")
        other_room = Room(name="other")
        db.add_all([room, other_room])
        db.flush()
        default = Credential(
            label="d", provider="openai", secret_enc=encrypt_secret("k-default"), hint="", is_default=True
        )
        in_room = Credential(
            room_id=room.id, label="o", provider="openai", secret_enc=encrypt_secret("k-room"), hint=""
        )
        elsewhere = Credential(
            room_id=other_room.id, label="x", provider="openai", secret_enc=encrypt_secret("k-elsewhere"), hint=""
        )
        own = Credential(room_id=room.id, label="a", provider="openai", secret_enc=encrypt_secret("k-agent"), hint="")
        db.add_all([default, in_room, elsewhere, own])
        db.flush()
        agent = Agent(room_id=room.id, name="a", provider="openai", model="gpt-5")
        # Without a room only global keys count; another room's keys are never used.
        assert resolve_credential(db, agent, None)[0] == "k-default"
        assert resolve_credential(db, agent, other_room)[0] == "k-elsewhere"
        assert resolve_credential(db, agent, room)[0] == "k-room"
        agent.credential_id = own.id
        assert resolve_credential(db, agent, room)[0] == "k-agent"
        db.rollback()

        # Without any stored Gemini key (other tests may have saved one) the env var is the last resort.
        db.query(Credential).filter(Credential.provider == "gemini").delete()
        gem = Agent(room_id="x", name="g", provider="gemini", model="gemini-2.5-flash")
        with pytest.raises(MissingCredential):
            resolve_credential(db, gem, None)
        monkeypatch.setitem(os.environ, "GEMINI_API_KEY", "env-key")
        assert resolve_credential(db, gem, None)[0] == "env-key"
        db.rollback()


async def test_plugins_are_loaded_from_plugins_dir(client):
    import shutil

    from app import plugins
    from app.config import get_settings
    from app.tools.base import ToolContext

    example = Path(__file__).resolve().parents[2] / "plugins" / "_example_plugin.py"
    target = get_settings().plugins_dir / "time_tools.py"
    shutil.copy(example, target)
    try:
        plugins._load_plugin_dir()
        tool = plugins.TOOLS["current_time"]
        out = await tool.run({"timezone": "UTC"}, ToolContext(Path("."), "r", "a", "a"))
        assert out.endswith("+00:00")
    finally:
        target.unlink()
        plugins.TOOLS.pop("current_time", None)


def test_openai_stream_that_goes_silent_is_a_provider_error():
    """A free model whose stream stalls must fail fast (agent loop retries / escalates), not hang the run."""
    import asyncio

    import httpx

    from app.providers.base import ChatRequest, ProviderError, StreamCallbacks

    class SilentStream:
        def __aiter__(self):
            return self

        async def __anext__(self):
            raise httpx.ReadTimeout("no data")

    class FakeCompletions:
        async def create(self, **kw):
            return SilentStream()

    class FakeClient:
        chat = type("Chat", (), {"completions": FakeCompletions()})()

    prov = openai_provider.OpenAIProvider()
    prov._client = lambda *a: FakeClient()
    req = ChatRequest(model="free", system="s", messages=[], tools=[], params={}, api_key="k", base_url="http://x")
    with pytest.raises(ProviderError, match="no answer"):
        asyncio.run(prov.chat(req, StreamCallbacks()))
