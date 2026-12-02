"""OpenAI and any OpenAI-compatible API (Ollama, OpenRouter, Groq, Mistral, DeepSeek, xAI, LM Studio...)."""

import base64
import json
from typing import Any

import httpx
import openai

from ..plugins import register_provider
from .base import (
    CALL_TAGS,
    ChatMessage,
    ChatRequest,
    ChatResponse,
    ParamSpec,
    Provider,
    ProviderError,
    StreamCallbacks,
    ToolCall,
    Usage,
)


def to_native(system: str, messages: list[ChatMessage]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if system:
        out.append({"role": "system", "content": system})
    for m in messages:
        if m.role == "user":
            if not m.attachments:
                out.append({"role": "user", "content": m.text})
                continue
            # Images as data URLs; PDFs and documents as extracted text (works with compatible servers too).
            parts: list[dict[str, Any]] = []
            for a in m.attachments:
                if a.kind == "image" and a.data:
                    url = f"data:{a.mime};base64,{base64.b64encode(a.data).decode()}"
                    parts.append({"type": "image_url", "image_url": {"url": url}})
                elif a.text:
                    parts.append({"type": "text", "text": f'<file name="{a.name}">\n{a.text}\n</file>'})
            parts.append({"type": "text", "text": m.text or "…"})
            out.append({"role": "user", "content": parts})
        elif m.role == "tool":
            for r in m.tool_results:
                content = f"ERROR: {r.content}" if r.is_error else r.content
                out.append({"role": "tool", "tool_call_id": r.call_id, "content": content})
        else:
            msg: dict[str, Any] = {"role": "assistant", "content": m.text or None}
            if m.tool_calls:
                msg["tool_calls"] = [
                    {
                        "id": c.id,
                        "type": "function",
                        "function": {"name": c.name, "arguments": json.dumps(c.arguments)},
                    }
                    for c in m.tool_calls
                ]
            elif not m.text:
                msg["content"] = "…"
            out.append(msg)
    return out


class _OpenAIBase(Provider):
    env_var = "OPENAI_API_KEY"
    params = [
        ParamSpec("temperature", "number", None, min=0, max=2),
        ParamSpec("max_tokens", "number", None, min=64, max=200000),
        ParamSpec("reasoning_effort", "select", "", ["", "minimal", "low", "medium", "high"]),
    ]

    def __init__(self) -> None:
        self._clients: dict[tuple[str | None, str | None], openai.AsyncOpenAI] = {}

    def _client(self, api_key: str | None, base_url: str | None) -> openai.AsyncOpenAI:
        key = (api_key, base_url)
        if key not in self._clients:
            try:
                self._clients[key] = openai.AsyncOpenAI(
                    # Local servers (Ollama, LM Studio) accept any key.
                    api_key=api_key or ("not-needed" if base_url else None),
                    base_url=base_url or None,
                    # A stream that sends nothing for 120 s is cut off (ProviderError -> the agent loop retries,
                    # then escalates) instead of blocking the run for the SDK default of 10 minutes.
                    timeout=httpx.Timeout(120.0, connect=15.0),
                )
            except openai.OpenAIError as exc:
                raise ProviderError(f"{self.label}: {exc}") from exc
        return self._clients[key]

    async def test_connection(self, api_key: str | None, base_url: str | None) -> str:
        client = self._client(api_key, base_url)
        try:
            page = await client.models.list()
        except openai.OpenAIError as exc:
            raise ProviderError(f"{self.label}: {exc}") from exc
        names = [m.id for m in page.data][:5]
        return "OK – " + ", ".join(names) if names else "OK"

    async def chat(self, req: ChatRequest, cb: StreamCallbacks) -> ChatResponse:
        client = self._client(req.api_key, req.base_url)
        p = req.params
        kwargs: dict[str, Any] = {
            "model": req.model,
            "messages": to_native(req.system, req.messages),
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if req.tools:
            kwargs["tools"] = [
                {
                    "type": "function",
                    "function": {"name": t.name, "description": t.description, "parameters": t.parameters},
                }
                for t in req.tools
            ]
        if p.get("temperature") not in (None, ""):
            kwargs["temperature"] = float(p["temperature"])
        if p.get("max_tokens"):
            # The official API renamed the field; compatible servers mostly know only max_tokens.
            field = "max_tokens" if req.base_url else "max_completion_tokens"
            kwargs[field] = int(p["max_tokens"])
        if p.get("reasoning_effort"):
            kwargs["reasoning_effort"] = p["reasoning_effort"]
        tags = CALL_TAGS.get()
        if tags and req.base_url:  # a gateway (LiteLLM): attribute the cost to the client and room
            kwargs["user"] = tags["user"]
            kwargs["extra_body"] = {"metadata": {"tags": tags["tags"]}}

        text_parts: list[str] = []
        calls: dict[int, dict[str, str]] = {}
        finish = None
        usage = Usage()
        served_model = req.model
        try:
            stream = await client.chat.completions.create(**kwargs)
            async for chunk in stream:
                if chunk.model:
                    served_model = chunk.model
                if chunk.usage:
                    cached = 0
                    details = getattr(chunk.usage, "prompt_tokens_details", None)
                    if details is not None:
                        cached = getattr(details, "cached_tokens", 0) or 0
                    usage = Usage(
                        input_tokens=(chunk.usage.prompt_tokens or 0) - cached,
                        output_tokens=chunk.usage.completion_tokens or 0,
                        cache_read_tokens=cached,
                    )
                if not chunk.choices:
                    continue
                choice = chunk.choices[0]
                delta = choice.delta
                if delta and delta.content:
                    text_parts.append(delta.content)
                    if cb.on_text:
                        await cb.on_text(delta.content)
                reasoning = getattr(delta, "reasoning_content", None) if delta else None
                if reasoning and cb.on_thinking:
                    await cb.on_thinking(reasoning)
                for tc in (delta.tool_calls or []) if delta else []:
                    slot = calls.setdefault(tc.index, {"id": "", "name": "", "arguments": ""})
                    if tc.id:
                        slot["id"] = tc.id
                    if tc.function and tc.function.name:
                        slot["name"] += tc.function.name
                    if tc.function and tc.function.arguments:
                        slot["arguments"] += tc.function.arguments
                if choice.finish_reason:
                    finish = choice.finish_reason
        except openai.AuthenticationError as exc:
            raise ProviderError(f"{self.label}: invalid API key") from exc
        except openai.NotFoundError as exc:
            raise ProviderError(f"{self.label}: model '{req.model}' not found") from exc
        except openai.RateLimitError as exc:
            raise ProviderError(f"{self.label}: rate limit or quota exceeded") from exc
        except openai.APIStatusError as exc:
            raise ProviderError(f"{self.label}: HTTP {exc.status_code} - {exc.message}") from exc
        except openai.APIConnectionError as exc:
            raise ProviderError(f"{self.label}: cannot connect ({req.base_url or 'api.openai.com'})") from exc
        except openai.OpenAIError as exc:
            raise ProviderError(f"{self.label}: {exc}") from exc
        except httpx.TimeoutException as exc:  # the stream went silent mid-answer (not wrapped by the SDK)
            raise ProviderError(f"{self.label}: no answer from the model for 120 s") from exc
        except httpx.HTTPError as exc:  # connection dropped mid-stream
            raise ProviderError(f"{self.label}: connection lost during the answer ({exc.__class__.__name__})") from exc

        text = "".join(text_parts)
        tool_calls = []
        for i, slot in sorted(calls.items()):
            try:
                args = json.loads(slot["arguments"] or "{}")
            except json.JSONDecodeError:
                args = {"__invalid_json__": slot["arguments"]}
            tool_calls.append(ToolCall(id=slot["id"] or f"call_{i}", name=slot["name"], arguments=args))
        if usage.input_tokens == 0 and usage.output_tokens == 0:
            # Server did not report usage: rough estimate so limits still apply.
            chars = sum(len(json.dumps(m)) for m in kwargs["messages"])
            usage = Usage(input_tokens=chars // 4, output_tokens=len(text) // 4)
        stop = {"stop": "end", "tool_calls": "tool_use", "length": "max_tokens", "content_filter": "refusal"}.get(
            finish or "", "end"
        )
        if tool_calls and stop == "end":
            stop = "tool_use"
        return ChatResponse(
            message=ChatMessage(role="assistant", text=text, tool_calls=tool_calls),
            usage=usage,
            stop_reason=stop,
            model=served_model,
            notice="Response blocked by the provider's content filter." if stop == "refusal" else None,
        )


@register_provider
class OpenAIProvider(_OpenAIBase):
    id = "openai"
    label = "OpenAI (GPT)"
    models = ["gpt-6-astra", "gpt-6.1-sol", "gpt-6.1-terra", "gpt-6-luna"]


@register_provider
class OpenAICompatibleProvider(_OpenAIBase):
    id = "openai_compatible"
    label = "OpenAI-compatible (Ollama, OpenRouter, Groq, Mistral…)"
    models = []
    needs_base_url = True
    env_var = None
