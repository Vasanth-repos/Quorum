from __future__ import annotations

import hashlib
import math
import re
from typing import Protocol, runtime_checkable

import httpx

_TOKEN_RE = re.compile(r"[a-z0-9_§\.]+")


@runtime_checkable
class EmbeddingProvider(Protocol):
    provider_name: str
    dimensions: int

    def embed_text(self, text: str) -> list[float]: ...

    def embed_batch(self, texts: list[str]) -> list[list[float]]: ...


class DeterministicHashEmbeddingProvider:
    """Offline reproducible dense projection embedding for local dev, CI, and pgvector testing."""

    def __init__(self, dimensions: int = 64) -> None:
        self.provider_name = "local_deterministic"
        self.dimensions = dimensions

    def embed_text(self, text: str) -> list[float]:
        vec = [0.0] * self.dimensions
        tokens = _TOKEN_RE.findall((text or "").lower())
        features: list[str] = list(tokens)
        for i in range(len(tokens) - 1):
            features.append(f"{tokens[i]}_{tokens[i + 1]}")
        for tok in tokens:
            if len(tok) >= 4:
                features.extend(tok[idx : idx + 3] for idx in range(len(tok) - 2))
        for feat in features:
            digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
            idx = int.from_bytes(digest[:4], "big") % self.dimensions
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[idx] += sign
        norm = math.sqrt(sum(v * v for v in vec))
        if norm > 0:
            vec = [round(v / norm, 6) for v in vec]
        return vec

    def embed_batch(self, texts: list[str]) -> list[list[float]]:
        return [self.embed_text(t) for t in texts]


class OpenAICompatibleEmbeddingProvider:
    """HTTP embedding provider compatible with OpenAI/Gemini/Vertex/vLLM /v1/embeddings endpoints."""

    def __init__(
        self,
        *,
        api_url: str,
        api_key: str,
        model: str = "text-embedding-3-small",
        dimensions: int = 64,
        timeout_seconds: float = 10.0,
    ) -> None:
        self.provider_name = f"openai_compatible:{model}"
        self.api_url = api_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.dimensions = dimensions
        self.timeout_seconds = timeout_seconds

    def embed_text(self, text: str) -> list[float]:
        return self.embed_batch([text])[0]

    def embed_batch(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        resp = httpx.post(
            f"{self.api_url}/embeddings",
            headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
            json={"model": self.model, "input": texts, "dimensions": self.dimensions},
            timeout=self.timeout_seconds,
        )
        resp.raise_for_status()
        payload = resp.json()
        data = sorted(payload["data"], key=lambda row: int(row["index"]))
        return [[float(x) for x in row["embedding"][: self.dimensions]] for row in data]


def get_embedding_provider(
    *,
    mode: str = "local_deterministic",
    dimensions: int = 64,
    api_url: str = "",
    api_key: str = "",
    model: str = "text-embedding-3-small",
) -> EmbeddingProvider:
    normalized = mode.lower().strip()
    if normalized == "openai_compatible" and api_url.strip() and api_key.strip():
        return OpenAICompatibleEmbeddingProvider(
            api_url=api_url,
            api_key=api_key,
            model=model,
            dimensions=dimensions,
        )
    return DeterministicHashEmbeddingProvider(dimensions=dimensions)
