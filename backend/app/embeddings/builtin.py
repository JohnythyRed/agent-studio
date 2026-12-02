"""Built-in embedding providers: OpenAI (+compatible, e.g. Ollama), Gemini, Voyage AI and an offline demo."""

import hashlib
import math
import re

import httpx
import openai
from google import genai
from google.genai import errors as genai_errors
from google.genai import types

from ..plugins import register_embedder
from ..providers.base import ProviderError
from .base import Embedder, EmbeddingResult, InputType, estimate_tokens


class _OpenAIEmbedder(Embedder):
    def __init__(self) -> None:
        self._clients: dict[tuple[str | None, str | None], openai.AsyncOpenAI] = {}

    async def embed(self, texts, model, input_type, api_key, base_url):
        key = (api_key, base_url)
        if key not in self._clients:
            self._clients[key] = openai.AsyncOpenAI(
                api_key=api_key or ("not-needed" if base_url else None), base_url=base_url or None
            )
        try:
            resp = await self._clients[key].embeddings.create(model=model, input=texts)
        except openai.AuthenticationError as exc:
            raise ProviderError(f"{self.label}: invalid API key") from exc
        except openai.APIStatusError as exc:
            raise ProviderError(f"{self.label}: HTTP {exc.status_code} - {exc.message}") from exc
        except openai.APIConnectionError as exc:
            raise ProviderError(f"{self.label}: cannot connect ({base_url or 'api.openai.com'})") from exc
        vectors = [d.embedding for d in sorted(resp.data, key=lambda d: d.index)]
        tokens = resp.usage.prompt_tokens if resp.usage else estimate_tokens(texts)
        return EmbeddingResult(vectors, tokens)


@register_embedder
class OpenAIEmbedder(_OpenAIEmbedder):
    id = "openai"
    label = "OpenAI"
    models = ["text-embedding-3-small", "text-embedding-3-large"]
    env_var = "OPENAI_API_KEY"


@register_embedder
class OpenAICompatibleEmbedder(_OpenAIEmbedder):
    id = "openai_compatible"
    label = "OpenAI-compatible (Ollama…)"
    models = ["bge-m3", "nomic-embed-text", "mxbai-embed-large"]
    needs_base_url = True
    batch_size = 32


@register_embedder
class GeminiEmbedder(Embedder):
    id = "gemini"
    label = "Google Gemini"
    models = ["gemini-embedding-001"]
    env_var = "GEMINI_API_KEY"
    batch_size = 50

    def __init__(self) -> None:
        self._clients: dict[str | None, genai.Client] = {}

    async def embed(self, texts, model, input_type, api_key, base_url):
        if api_key not in self._clients:
            self._clients[api_key] = genai.Client(api_key=api_key) if api_key else genai.Client()
        task = "RETRIEVAL_QUERY" if input_type == "query" else "RETRIEVAL_DOCUMENT"
        try:
            resp = await self._clients[api_key].aio.models.embed_content(
                model=model, contents=texts, config=types.EmbedContentConfig(task_type=task)
            )
        except genai_errors.APIError as exc:
            raise ProviderError(f"Gemini: HTTP {exc.code} - {exc.message}") from exc
        return EmbeddingResult([list(e.values or []) for e in resp.embeddings or []], estimate_tokens(texts))


@register_embedder
class VoyageEmbedder(Embedder):
    """Voyage AI – the embedding provider Anthropic recommends for use with Claude."""

    id = "voyage"
    label = "Voyage AI"
    models = ["voyage-3.5", "voyage-3.5-lite", "voyage-3-large", "voyage-multilingual-2"]
    env_var = "VOYAGE_API_KEY"
    batch_size = 64

    async def embed(self, texts, model, input_type, api_key, base_url):
        url = (base_url or "https://api.voyageai.com/v1").rstrip("/") + "/embeddings"
        try:
            async with httpx.AsyncClient(timeout=60) as client:
                resp = await client.post(
                    url,
                    headers={"Authorization": f"Bearer {api_key}"},
                    json={"input": texts, "model": model, "input_type": input_type},
                )
        except httpx.HTTPError as exc:
            raise ProviderError(f"Voyage AI: cannot connect ({exc})") from exc
        if resp.status_code == 401:
            raise ProviderError("Voyage AI: invalid API key")
        if resp.status_code >= 400:
            raise ProviderError(f"Voyage AI: HTTP {resp.status_code} - {resp.text[:200]}")
        data = resp.json()
        vectors = [d["embedding"] for d in sorted(data["data"], key=lambda d: d["index"])]
        return EmbeddingResult(vectors, data.get("usage", {}).get("total_tokens") or estimate_tokens(texts))


@register_embedder
class MockEmbedder(Embedder):
    """Offline hashed bag-of-words vectors: lets you try RAG (and run tests) without any API."""

    id = "mock"
    label = "Demo (offline)"
    models = ["demo-embed"]
    needs_api_key = False
    dims = 256

    async def embed(self, texts: list[str], model: str, input_type: InputType, api_key, base_url):
        vectors = []
        for text in texts:
            vec = [0.0] * self.dims
            for word in re.findall(r"\w{3,}", text.lower()):
                h = int.from_bytes(hashlib.md5(word.encode()).digest()[:4], "little")
                vec[h % self.dims] += 1.0
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            vectors.append([v / norm for v in vec])
        return EmbeddingResult(vectors, estimate_tokens(texts))
