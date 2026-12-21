from collections.abc import Sequence
from typing import Protocol

import httpx

from sales_core.db.models import EMBEDDING_DIMENSIONS
from sales_core.deepinfra import DeepInfraError, make_client, post_json


class Embedder(Protocol):
    @property
    def model(self) -> str: ...

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class DeepInfraEmbedder:
    def __init__(
        self,
        api_key: str,
        model: str,
        *,
        batch_size: int = 64,
        client: httpx.Client | None = None,
    ) -> None:
        self._model = model
        self._batch_size = batch_size
        self._client = client or make_client(api_key)

    @property
    def model(self) -> str:
        return self._model

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self._batch_size):
            vectors.extend(self._embed_batch(texts[start : start + self._batch_size]))
        return vectors

    def _embed_batch(self, batch: Sequence[str]) -> list[list[float]]:
        body = post_json(
            self._client, "/v1/openai/embeddings", {"model": self._model, "input": list(batch)}
        )
        items = sorted(body["data"], key=lambda item: item["index"])
        vectors: list[list[float]] = [item["embedding"] for item in items]
        if len(vectors) != len(batch):
            raise DeepInfraError(f"asked for {len(batch)} embeddings, received {len(vectors)}")
        wrong = {len(vector) for vector in vectors} - {EMBEDDING_DIMENSIONS}
        if wrong:
            raise DeepInfraError(
                f"{self._model} returned {sorted(wrong)} dimensions, "
                f"the index stores {EMBEDDING_DIMENSIONS}"
            )
        return vectors
