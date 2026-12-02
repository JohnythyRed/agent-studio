"""Embedding models turn text into vectors for semantic (RAG) search."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Literal

# "document" when indexing, "query" when searching (some models embed them differently).
InputType = Literal["document", "query"]


@dataclass
class EmbeddingResult:
    vectors: list[list[float]]
    tokens: int  # billed input tokens (estimated when the API does not report them)


class Embedder(ABC):
    id: str
    label: str
    models: list[str] = []
    needs_api_key: bool = True
    needs_base_url: bool = False
    env_var: str | None = None
    batch_size: int = 64

    @abstractmethod
    async def embed(
        self, texts: list[str], model: str, input_type: InputType, api_key: str | None, base_url: str | None
    ) -> EmbeddingResult:
        """Embed one batch (at most `batch_size` texts)."""

    def describe(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "models": self.models,
            "needs_api_key": self.needs_api_key,
            "needs_base_url": self.needs_base_url,
        }


def estimate_tokens(texts: list[str]) -> int:
    return sum(len(t) for t in texts) // 4 + len(texts)
