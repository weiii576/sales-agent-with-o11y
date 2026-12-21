import time
from collections.abc import Sequence
from typing import Protocol

import httpx

from sales_core.db.models import EMBEDDING_DIMENSIONS

_RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}


class Embedder(Protocol):
    @property
    def model(self) -> str: ...

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class EmbeddingError(RuntimeError):
    pass


class DeepInfraEmbedder:
    def __init__(
        self,
        api_key: str,
        model: str,
        *,
        batch_size: int = 64,
        max_attempts: int = 4,
        client: httpx.Client | None = None,
    ) -> None:
        self._model = model
        self._batch_size = batch_size
        self._max_attempts = max_attempts
        self._client = client or httpx.Client(
            base_url="https://api.deepinfra.com/v1/openai",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=60,
        )

    @property
    def model(self) -> str:
        return self._model

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self._batch_size):
            vectors.extend(self._embed_batch(texts[start : start + self._batch_size]))
        return vectors

    def _embed_batch(self, batch: Sequence[str]) -> list[list[float]]:
        for attempt in range(1, self._max_attempts + 1):
            try:
                response = self._client.post(
                    "/embeddings", json={"model": self._model, "input": list(batch)}
                )
            except httpx.TransportError as error:
                failure = f"transport error: {error}"
            else:
                if response.status_code == 200:
                    return self._parse(response, expected=len(batch))
                failure = f"HTTP {response.status_code}: {response.text[:200]}"
                if response.status_code not in _RETRYABLE_STATUS:
                    raise EmbeddingError(f"{self._model} rejected the request, {failure}")
            if attempt < self._max_attempts:
                time.sleep(min(2.0**attempt, 20.0))
        raise EmbeddingError(
            f"{self._model} failed after {self._max_attempts} attempts, last {failure}"
        )

    def _parse(self, response: httpx.Response, *, expected: int) -> list[list[float]]:
        items = sorted(response.json()["data"], key=lambda item: item["index"])
        vectors: list[list[float]] = [item["embedding"] for item in items]
        if len(vectors) != expected:
            raise EmbeddingError(f"asked for {expected} embeddings, received {len(vectors)}")
        wrong = {len(vector) for vector in vectors} - {EMBEDDING_DIMENSIONS}
        if wrong:
            raise EmbeddingError(
                f"{self._model} returned {sorted(wrong)} dimensions, "
                f"the index stores {EMBEDDING_DIMENSIONS}"
            )
        return vectors
