"""Google Gemini via the official `google-genai` SDK."""

import uuid
from typing import Any

from google import genai
from google.genai import errors as genai_errors
from google.genai import types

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

# Prefix for call ids we invent when Gemini returns a call without one.
_LOCAL_ID = "gemloc_"


def _merge_parts(parts: list[types.Part]) -> list[types.Part]:
    """Join streamed text fragments while keeping thought signatures."""
    out: list[types.Part] = []
    for part in parts:
        prev = out[-1] if out else None
        if (
            prev is not None
            and part.text is not None
            and prev.text is not None
            and bool(prev.thought) == bool(part.thought)
            and not (prev.thought_signature and part.thought_signature)
            and prev.function_call is None
        ):
            prev.text += part.text
            prev.thought_signature = prev.thought_signature or part.thought_signature
        else:
            out.append(part.model_copy())
    return out


def to_native(messages: list[ChatMessage]) -> list[types.Content]:
    out: list[types.Content] = []
    for m in messages:
        if m.role == "user":
            role, parts = "user", []
            for a in m.attachments:
                if a.kind in ("image", "pdf") and a.data:
                    parts.append(types.Part(inline_data=types.Blob(mime_type=a.mime, data=a.data)))
                elif a.text:
                    parts.append(types.Part(text=f'<file name="{a.name}">\n{a.text}\n</file>'))
            parts.append(types.Part(text=m.text or "…"))
        elif m.role == "tool":
            role = "user"
            parts = []
            for r in m.tool_results:
                response = {"error": r.content} if r.is_error else {"result": r.content}
                fr = types.FunctionResponse(name=r.name, response=response)
                if not r.call_id.startswith(_LOCAL_ID):
                    fr.id = r.call_id
                parts.append(types.Part(function_response=fr))
        else:
            role = "model"
            if m.raw and m.raw.get("provider") == "gemini":
                parts = [types.Part.model_validate(p) for p in m.raw["data"]]
            else:
                parts = []
                if m.text:
                    parts.append(types.Part(text=m.text))
                for c in m.tool_calls:
                    parts.append(types.Part(function_call=types.FunctionCall(name=c.name, args=c.arguments)))
            if not parts:
                parts = [types.Part(text="…")]
        if out and out[-1].role == role:
            out[-1].parts = (out[-1].parts or []) + parts
        else:
            out.append(types.Content(role=role, parts=parts))
    return out


@register_provider
class GeminiProvider(Provider):
    id = "gemini"
    label = "Google Gemini"
    models = ["gemini-2.5-pro", "gemini-2.5-flash", "gemini-2.5-flash-lite"]
    env_var = "GEMINI_API_KEY"
    params = [
        ParamSpec("temperature", "number", None, min=0, max=2),
        ParamSpec("max_tokens", "number", None, min=64, max=65536),
        ParamSpec("show_thinking", "boolean", True),
    ]

    def __init__(self) -> None:
        self._clients: dict[str | None, genai.Client] = {}

    def _client(self, api_key: str | None) -> genai.Client:
        if api_key not in self._clients:
            try:
                self._clients[api_key] = genai.Client(api_key=api_key) if api_key else genai.Client()
            except Exception as exc:  # the SDK raises ValueError when no key is found
                raise ProviderError(f"Gemini: {exc}") from exc
        return self._clients[api_key]

    async def test_connection(self, api_key: str | None, base_url: str | None) -> str:
        # Listing models proves the key works without spending tokens.
        names = []
        try:
            pager = await self._client(api_key).aio.models.list(config={"page_size": 5})
            async for model in pager:
                names.append((model.name or "").removeprefix("models/"))
                if len(names) >= 5:
                    break
        except genai_errors.APIError as exc:
            raise ProviderError(f"Gemini: HTTP {exc.code} - {exc.message}") from exc
        return "OK – " + ", ".join(names)

    async def chat(self, req: ChatRequest, cb: StreamCallbacks) -> ChatResponse:
        client = self._client(req.api_key)
        p = req.params
        config = types.GenerateContentConfig(
            system_instruction=req.system or None,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            thinking_config=types.ThinkingConfig(include_thoughts=bool(p.get("show_thinking", True))),
        )
        if req.tools:
            config.tools = [
                types.Tool(
                    function_declarations=[
                        types.FunctionDeclaration(
                            name=t.name, description=t.description, parameters_json_schema=t.parameters
                        )
                        for t in req.tools
                    ]
                )
            ]
        if p.get("temperature") not in (None, ""):
            config.temperature = float(p["temperature"])
        if p.get("max_tokens"):
            config.max_output_tokens = int(p["max_tokens"])

        parts: list[types.Part] = []
        usage = Usage()
        finish: Any = None
        served_model = req.model
        try:
            stream = await client.aio.models.generate_content_stream(
                model=req.model, contents=to_native(req.messages), config=config
            )
            async for chunk in stream:
                if chunk.model_version:
                    served_model = chunk.model_version
                if chunk.usage_metadata:
                    um = chunk.usage_metadata
                    cached = um.cached_content_token_count or 0
                    usage = Usage(
                        input_tokens=(um.prompt_token_count or 0) - cached,
                        # Thinking tokens are billed as output.
                        output_tokens=(um.candidates_token_count or 0) + (um.thoughts_token_count or 0),
                        cache_read_tokens=cached,
                    )
                if not chunk.candidates:
                    continue
                cand = chunk.candidates[0]
                if cand.finish_reason:
                    finish = cand.finish_reason
                for part in cand.content.parts if cand.content and cand.content.parts else []:
                    parts.append(part)
                    if part.text and part.thought:
                        if cb.on_thinking:
                            await cb.on_thinking(part.text)
                    elif part.text and cb.on_text:
                        await cb.on_text(part.text)
        except genai_errors.APIError as exc:
            if exc.code in (401, 403):
                raise ProviderError("Gemini: invalid API key or no access") from exc
            if exc.code == 404:
                raise ProviderError(f"Gemini: model '{req.model}' not found") from exc
            if exc.code == 429:
                raise ProviderError("Gemini: rate limit or quota exceeded") from exc
            raise ProviderError(f"Gemini: HTTP {exc.code} - {exc.message}") from exc

        parts = _merge_parts(parts)
        text = "".join(pt.text for pt in parts if pt.text and not pt.thought)
        calls = []
        for pt in parts:
            if pt.function_call:
                fc = pt.function_call
                calls.append(
                    ToolCall(
                        id=fc.id or f"{_LOCAL_ID}{uuid.uuid4().hex[:12]}",
                        name=fc.name or "",
                        arguments=dict(fc.args or {}),
                    )
                )
        reason = getattr(finish, "name", str(finish or ""))
        if calls:
            stop = "tool_use"
        elif reason == "MAX_TOKENS":
            stop = "max_tokens"
        elif reason in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION"):
            stop = "refusal"
        else:
            stop = "end"
        return ChatResponse(
            message=ChatMessage(
                role="assistant",
                text=text,
                tool_calls=calls,
                raw={"provider": self.id, "data": [pt.model_dump(mode="json", exclude_none=True) for pt in parts]},
            ),
            usage=usage,
            stop_reason=stop,
            model=served_model,
            notice=f"Gemini stopped the response ({reason})." if stop == "refusal" else None,
        )
