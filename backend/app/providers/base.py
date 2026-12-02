"""Provider-neutral chat types and the Provider interface.

Every model provider converts this neutral conversation format into its own
API shape. Assistant turns keep the provider's raw response (`raw`) so that
provider-specific data - Claude thinking blocks, Gemini thought signatures -
is sent back unchanged on the next request to the same provider.
"""

from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Literal


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]  # JSON Schema of the arguments object


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class ToolResult:
    call_id: str
    name: str
    content: str
    is_error: bool = False


@dataclass
class Attachment:
    """A file sent with a user message. Images/PDFs go to the model natively where supported;
    `text` is the extracted content used for everything else (and for providers without PDF input)."""

    name: str
    mime: str
    kind: Literal["image", "pdf", "text", "other"]
    data: bytes | None = None
    text: str | None = None
    path: str = ""  # location in the room workspace


@dataclass
class ChatMessage:
    role: Literal["user", "assistant", "tool"]
    text: str = ""
    attachments: list[Attachment] = field(default_factory=list)
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_results: list[ToolResult] = field(default_factory=list)
    # {"provider": "anthropic", "data": <native payload>} for assistant turns.
    raw: dict[str, Any] | None = None
    # "provider:model" that wrote an assistant turn within a run. When an agent switches models
    # (cheaper / stronger model), turns of the other models are passed on as plain text.
    origin: str = ""


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0


# Who a model call is for: set per run (engine/runner.py), sent to OpenAI-compatible gateways such as LiteLLM as
# `user` and `metadata.tags`, so their cost reports split spending by client (building) and room.
CALL_TAGS: ContextVar[dict[str, Any] | None] = ContextVar("call_tags", default=None)


def call_tags(building: str, room: str) -> dict[str, Any]:
    return {"user": f"{building}/{room}"[:200], "tags": [f"client:{building}", f"room:{room}"[:120]]}


@dataclass
class ChatRequest:
    model: str
    system: str
    messages: list[ChatMessage]
    tools: list[ToolSpec]
    params: dict[str, Any]
    api_key: str | None
    base_url: str | None = None


@dataclass
class ChatResponse:
    message: ChatMessage
    usage: Usage
    # end | tool_use | max_tokens | refusal | other
    stop_reason: str
    model: str  # model that actually served the request
    notice: str | None = None  # e.g. refusal explanation, fallback info


@dataclass
class StreamCallbacks:
    on_text: Callable[[str], Awaitable[None]] | None = None
    on_thinking: Callable[[str], Awaitable[None]] | None = None


@dataclass
class ParamSpec:
    """Describes a provider parameter so the UI can render a form field."""

    key: str
    type: Literal["select", "number", "boolean", "text"]
    default: Any = None
    options: list[str] | None = None
    min: float | None = None
    max: float | None = None


class ProviderError(Exception):
    """Error with a message safe to show in the UI."""


class Provider(ABC):
    id: str
    label: str
    # Shown as suggestions in the agent editor; any model id can be typed.
    models: list[str] = []
    needs_api_key: bool = True
    needs_base_url: bool = False
    env_var: str | None = None
    params: list[ParamSpec] = []

    @abstractmethod
    async def chat(self, req: ChatRequest, cb: StreamCallbacks) -> ChatResponse:
        """Run one model call (streaming text through `cb`) and return the full turn."""

    async def test_connection(self, api_key: str | None, base_url: str | None) -> str:
        """Cheap request proving that the key works. Returns a short status text."""
        resp = await self.chat(
            ChatRequest(
                model=self.models[0] if self.models else "",
                system="",
                messages=[ChatMessage(role="user", text="Reply with: OK")],
                tools=[],
                params={"max_tokens": 64},
                api_key=api_key,
                base_url=base_url,
            ),
            StreamCallbacks(),
        )
        return resp.message.text.strip()[:100] or "OK"

    def describe(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "models": self.models,
            "needs_api_key": self.needs_api_key,
            "needs_base_url": self.needs_base_url,
            "params": [p.__dict__ for p in self.params],
        }
