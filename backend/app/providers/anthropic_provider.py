"""Anthropic Claude via the official `anthropic` SDK (Messages API, streaming)."""

import base64
import re
from typing import Any

import anthropic

from ..plugins import register_provider
from .base import (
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

FALLBACK_BETA = "server-side-fallback-2026-07-01"


def _version(model: str) -> tuple[str, tuple[int, int]] | None:
    m = re.match(r"claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?(?:\b|-|$)", model)
    if not m:
        return None
    return m.group(1), (int(m.group(2)), int(m.group(3) or 0))


def supports_adaptive_thinking(model: str) -> bool:
    v = _version(model)
    return v is not None and v[1] >= (4, 6)


def supports_server_fallback(model: str) -> bool:
    # Claude API server-side fallback exists for the 5.x Opus/Fable line and Sonnet 5.5,
    # not for Haiku (a fallback list there is rejected).
    v = _version(model)
    if v is None:
        return False
    family, ver = v
    if family in ("opus", "fable"):
        return ver >= (5, 0)
    if family == "sonnet":
        return ver >= (5, 5)
    return False


def _echo_blocks(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Blocks of a previous assistant turn, prepared to be sent back.

    After a mid-output server-side fallback, everything except text before the
    last `fallback` marker must be omitted; the marker itself is dropped.
    """
    last_fallback = max((i for i, b in enumerate(blocks) if b.get("type") == "fallback"), default=-1)
    out = []
    for i, block in enumerate(blocks):
        if i < last_fallback and block.get("type") != "text":
            continue
        if block.get("type") == "fallback":
            continue
        if block.get("type") == "text" and not block.get("text"):
            continue
        out.append(block)
    return out


def _attachment_blocks(m: ChatMessage) -> list[dict[str, Any]]:
    """Images and PDFs as native blocks (placed before the text), other files as extracted text."""
    blocks: list[dict[str, Any]] = []
    for a in m.attachments:
        if a.kind == "image" and a.data:
            data = base64.b64encode(a.data).decode()
            blocks.append({"type": "image", "source": {"type": "base64", "media_type": a.mime, "data": data}})
        elif a.kind == "pdf" and a.data:
            data = base64.b64encode(a.data).decode()
            blocks.append(
                {
                    "type": "document",
                    "source": {"type": "base64", "media_type": "application/pdf", "data": data},
                    "title": a.name,
                }
            )
        elif a.text:
            blocks.append({"type": "text", "text": f'<file name="{a.name}">\n{a.text}\n</file>'})
    return blocks


def to_native(messages: list[ChatMessage]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in messages:
        if m.role == "user":
            role, content = "user", [*_attachment_blocks(m), {"type": "text", "text": m.text or "…"}]
        elif m.role == "tool":
            role = "user"
            content = [
                {
                    "type": "tool_result",
                    "tool_use_id": r.call_id,
                    "content": r.content,
                    "is_error": r.is_error,
                }
                for r in m.tool_results
            ]
        else:
            role = "assistant"
            content = []
            if m.raw and m.raw.get("provider") == "anthropic":
                content = _echo_blocks(m.raw["data"])
            if not content:
                if m.text:
                    content.append({"type": "text", "text": m.text})
                for call in m.tool_calls:
                    content.append({"type": "tool_use", "id": call.id, "name": call.name, "input": call.arguments})
            if not content:
                content = [{"type": "text", "text": "…"}]
        if out and out[-1]["role"] == role:
            out[-1]["content"].extend(content)
        else:
            out.append({"role": role, "content": content})
    return out


@register_provider
class AnthropicProvider(Provider):
    id = "anthropic"
    label = "Anthropic (Claude)"
    models = ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-fable-5-1"]
    env_var = "ANTHROPIC_API_KEY"
    params = [
        ParamSpec("effort", "select", "high", ["", "low", "medium", "high", "xhigh", "max"]),
        ParamSpec("max_tokens", "number", 64000, min=256, max=128000),
        ParamSpec("show_thinking", "boolean", True),
        ParamSpec("refusal_fallback", "boolean", True),
    ]

    def __init__(self) -> None:
        self._clients: dict[tuple[str | None, str | None], anthropic.AsyncAnthropic] = {}

    def _client(self, api_key: str | None, base_url: str | None) -> anthropic.AsyncAnthropic:
        key = (api_key, base_url)
        if key not in self._clients:
            kwargs: dict[str, Any] = {}
            if api_key:
                kwargs["api_key"] = api_key
            if base_url:
                kwargs["base_url"] = base_url
            try:
                self._clients[key] = anthropic.AsyncAnthropic(**kwargs)
            except anthropic.AnthropicError as exc:
                raise ProviderError(f"Anthropic: {exc}") from exc
        return self._clients[key]

    async def test_connection(self, api_key: str | None, base_url: str | None) -> str:
        # Listing models proves the key works without spending tokens.
        try:
            page = await self._client(api_key, base_url).models.list(limit=5)
        except anthropic.AuthenticationError as exc:
            raise ProviderError("Anthropic: invalid API key") from exc
        except anthropic.AnthropicError as exc:
            raise ProviderError(f"Anthropic: {exc}") from exc
        return "OK – " + ", ".join(m.id for m in page.data)

    async def chat(self, req: ChatRequest, cb: StreamCallbacks) -> ChatResponse:
        client = self._client(req.api_key, req.base_url)
        p = req.params
        kwargs: dict[str, Any] = {
            "model": req.model,
            "max_tokens": int(p.get("max_tokens") or 64000),
            "messages": to_native(req.messages),
            # Automatic prompt caching: the growing agent history is re-read every step.
            "cache_control": {"type": "ephemeral"},
        }
        if req.system and p.get("cache_system"):
            # Explicit breakpoint on a large, reused system prompt (e.g. a whole document
            # while writing contextual chunks for each of its pieces).
            kwargs["system"] = [{"type": "text", "text": req.system, "cache_control": {"type": "ephemeral"}}]
        elif req.system:
            kwargs["system"] = req.system
        if req.tools:
            kwargs["tools"] = [
                {"name": t.name, "description": t.description, "input_schema": t.parameters} for t in req.tools
            ]
        if supports_adaptive_thinking(req.model):
            show = p.get("show_thinking", True)
            kwargs["thinking"] = {"type": "adaptive", "display": "summarized" if show else "omitted"}
            if p.get("effort"):
                kwargs["output_config"] = {"effort": p["effort"]}

        use_fallback = p.get("refusal_fallback", True) and supports_server_fallback(req.model) and not req.base_url
        try:
            if use_fallback:
                stream_cm = client.beta.messages.stream(**kwargs, betas=[FALLBACK_BETA], fallbacks="default")
            else:
                stream_cm = client.messages.stream(**kwargs)
            async with stream_cm as stream:
                async for event in stream:
                    if event.type != "content_block_delta":
                        continue
                    delta = event.delta
                    if delta.type == "text_delta" and cb.on_text:
                        await cb.on_text(delta.text)
                    elif delta.type == "thinking_delta" and cb.on_thinking and delta.thinking:
                        await cb.on_thinking(delta.thinking)
                final = await stream.get_final_message()
        except anthropic.AuthenticationError as exc:
            raise ProviderError("Anthropic: invalid API key") from exc
        except anthropic.PermissionDeniedError as exc:
            raise ProviderError(f"Anthropic: permission denied - {exc.message}") from exc
        except anthropic.NotFoundError as exc:
            raise ProviderError(f"Anthropic: model '{req.model}' not found") from exc
        except anthropic.RateLimitError as exc:
            raise ProviderError("Anthropic: rate limit reached, try again later") from exc
        except anthropic.BadRequestError as exc:
            raise ProviderError(f"Anthropic: {exc.message}") from exc
        except anthropic.APIStatusError as exc:
            raise ProviderError(f"Anthropic: HTTP {exc.status_code} - {exc.message}") from exc
        except anthropic.APIConnectionError as exc:
            raise ProviderError("Anthropic: network error") from exc
        except anthropic.AnthropicError as exc:
            raise ProviderError(f"Anthropic: {exc}") from exc

        blocks = [b.model_dump(mode="json", exclude_none=True) for b in final.content]
        text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
        calls = [
            ToolCall(id=b["id"], name=b["name"], arguments=b.get("input") or {})
            for b in blocks
            if b.get("type") == "tool_use"
        ]
        u = final.usage
        usage = Usage(
            input_tokens=u.input_tokens or 0,
            output_tokens=u.output_tokens or 0,
            cache_read_tokens=getattr(u, "cache_read_input_tokens", 0) or 0,
            cache_write_tokens=getattr(u, "cache_creation_input_tokens", 0) or 0,
        )
        stop = {
            "end_turn": "end",
            "tool_use": "tool_use",
            "max_tokens": "max_tokens",
            "refusal": "refusal",
        }.get(final.stop_reason or "", "other")
        notice = None
        if stop == "refusal":
            details = getattr(final, "stop_details", None)
            category = getattr(details, "category", None) if details else None
            notice = f"Model declined the request (category: {category or 'unknown'})."
        elif any(b.get("type") == "fallback" for b in blocks):
            notice = f"Served by fallback model {final.model}."
        return ChatResponse(
            message=ChatMessage(
                role="assistant",
                text=text,
                tool_calls=calls,
                raw={"provider": self.id, "data": blocks},
            ),
            usage=usage,
            stop_reason=stop,
            model=final.model,
            notice=notice,
        )
