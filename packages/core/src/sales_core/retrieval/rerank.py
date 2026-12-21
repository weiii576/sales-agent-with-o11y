from collections.abc import Sequence
from typing import Protocol

import httpx

from sales_core.deepinfra import DeepInfraError, make_client, post_json


class Reranker(Protocol):
    def score(self, query: str, documents: Sequence[str]) -> list[float]: ...


class DeepInfraReranker:
    def __init__(self, api_key: str, model: str, *, client: httpx.Client | None = None) -> None:
        self._model = model
        self._client = client or make_client(api_key)

    def score(self, query: str, documents: Sequence[str]) -> list[float]:
        if not documents:
            return []
        body = post_json(
            self._client,
            f"/v1/inference/{self._model}",
            {"queries": [query], "documents": list(documents)},
        )
        scores: list[float] = body["scores"]
        if len(scores) != len(documents):
            raise DeepInfraError(
                f"asked to score {len(documents)} documents, received {len(scores)} scores"
            )
        return scores
