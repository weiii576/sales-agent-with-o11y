import json
import os

import httpx
import pytest
from sales_core.db.models import EMBEDDING_DIMENSIONS
from sales_core.deepinfra import DeepInfraError
from sales_core.index.embeddings import DeepInfraEmbedder

LIVE_KEY = os.environ.get("DEEPINFRA_API_KEY") or None


def _client(handler: httpx.MockTransport) -> httpx.Client:
    return httpx.Client(base_url="https://embeddings.test", transport=handler)


def _vectors(count: int, dimensions: int = EMBEDDING_DIMENSIONS) -> dict[str, object]:
    return {"data": [{"index": i, "embedding": [float(i)] * dimensions} for i in range(count)]}


def test_texts_are_sent_in_batches_and_returned_in_order() -> None:
    batches: list[list[str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        batch = json.loads(request.content)["input"]
        batches.append(batch)
        return httpx.Response(200, json=_vectors(len(batch)))

    embedder = DeepInfraEmbedder(
        "key", "model", batch_size=2, client=_client(httpx.MockTransport(handler))
    )

    vectors = embedder.embed(["a", "b", "c"])

    assert batches == [["a", "b"], ["c"]]
    assert [vector[0] for vector in vectors] == [0.0, 1.0, 0.0]


def test_rate_limited_request_is_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sales_core.deepinfra.time.sleep", lambda seconds: None)
    statuses = iter([429, 503, 200])

    def handler(request: httpx.Request) -> httpx.Response:
        status = next(statuses)
        return httpx.Response(status, json=_vectors(1) if status == 200 else {})

    embedder = DeepInfraEmbedder("key", "model", client=_client(httpx.MockTransport(handler)))

    assert len(embedder.embed(["a"])) == 1


def test_rejected_request_fails_without_retrying() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(401, json={"detail": "bad key"})

    embedder = DeepInfraEmbedder("key", "model", client=_client(httpx.MockTransport(handler)))

    with pytest.raises(DeepInfraError, match="HTTP 401"):
        embedder.embed(["a"])
    assert calls == 1


def test_vectors_of_the_wrong_size_are_refused() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_vectors(1, dimensions=768))

    embedder = DeepInfraEmbedder("key", "model", client=_client(httpx.MockTransport(handler)))

    with pytest.raises(DeepInfraError, match="768"):
        embedder.embed(["a"])


@pytest.mark.skipif(LIVE_KEY is None, reason="DEEPINFRA_API_KEY is not set")
def test_live_embedding_places_a_warranty_question_nearer_the_warranty_text() -> None:
    assert LIVE_KEY is not None
    embedder = DeepInfraEmbedder(LIVE_KEY, "BAAI/bge-m3")

    question, warranty, shipping = embedder.embed(
        ["耳機壞了可以免費修嗎", "耳機類產品保固一年，自發票日起算。", "單筆訂單滿額免運費。"]
    )

    def cosine(a: list[float], b: list[float]) -> float:
        dot = sum(x * y for x, y in zip(a, b, strict=True))
        return dot / (sum(x * x for x in a) ** 0.5 * sum(y * y for y in b) ** 0.5)

    assert len(question) == EMBEDDING_DIMENSIONS
    assert cosine(question, warranty) > cosine(question, shipping)
