import json
import os
from collections.abc import Sequence

import httpx
import pytest
from sales_core.db.models import EMBEDDING_DIMENSIONS, Chunk, SourceType
from sales_core.deepinfra import DeepInfraError
from sales_core.retrieval.rerank import DeepInfraReranker
from sales_core.retrieval.search import RetrievalConfig, Retriever
from sqlalchemy import Engine, insert

LIVE_KEY = os.environ.get("DEEPINFRA_API_KEY") or None


def _direction(*weights: float) -> list[float]:
    vector = [0.0] * EMBEDDING_DIMENSIONS
    vector[: len(weights)] = weights
    return vector


class QueryPointsAt:
    model = "fake-model"

    def __init__(self, *weights: float) -> None:
        self._vector = _direction(*weights)

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._vector for _ in texts]


class ScoresByContent:
    def __init__(self, scores: dict[str, float]) -> None:
        self._scores = scores
        self.calls = 0

    def score(self, query: str, documents: Sequence[str]) -> list[float]:
        self.calls += 1
        return [self._scores.get(document, 0.0) for document in documents]


def _add(
    engine: Engine,
    chunk_id: str,
    content: str,
    embedding: list[float],
    *,
    doc_id: str | None = None,
    source_type: SourceType = SourceType.DOC,
    tenant_id: str | None = None,
    embedded_text: str | None = None,
) -> None:
    with engine.begin() as connection:
        connection.execute(
            insert(Chunk).values(
                chunk_id=chunk_id,
                doc_id=doc_id or f"kb/{chunk_id}.md",
                source_type=source_type,
                tenant_id=tenant_id,
                ordinal=0,
                embedded_text=embedded_text or content,
                content=content,
                embedding=embedding,
                content_hash=chunk_id,
                source_version="test",
            )
        )


def test_reranker_scores_decide_the_order_and_the_top_score(clean_index: Engine) -> None:
    _add(clean_index, "near", "配送說明", _direction(1.0, 0.1))
    _add(clean_index, "far", "耳機保固", _direction(0.1, 1.0))
    reranker = ScoresByContent({"配送說明": 0.2, "耳機保固": 0.9})

    result = Retriever(clean_index, QueryPointsAt(1.0), reranker).search("耳機保固多久")

    assert [chunk.content for chunk in result.chunks] == ["耳機保固", "配送說明"]
    assert result.top_score == 0.9


def test_without_the_reranker_the_nearest_chunk_comes_first(clean_index: Engine) -> None:
    _add(clean_index, "near", "配送說明", _direction(1.0, 0.1))
    _add(clean_index, "far", "耳機保固", _direction(0.1, 1.0))
    reranker = ScoresByContent({})

    result = Retriever(
        clean_index, QueryPointsAt(1.0), reranker, RetrievalConfig(use_reranker=False)
    ).search("配送")

    assert [chunk.content for chunk in result.chunks] == ["配送說明", "耳機保固"]
    assert reranker.calls == 0


def test_only_the_configured_number_of_results_is_returned(clean_index: Engine) -> None:
    for index in range(4):
        _add(clean_index, f"c{index}", f"內容 {index}", _direction(1.0, index / 10))
    reranker = ScoresByContent({f"內容 {index}": index / 10 for index in range(4)})

    result = Retriever(
        clean_index, QueryPointsAt(1.0), reranker, RetrievalConfig(result_count=2)
    ).search("內容")

    assert [chunk.content for chunk in result.chunks] == ["內容 3", "內容 2"]
    assert len(result.candidate_doc_ids) == 4


def test_another_tenants_chunks_are_never_returned(clean_index: Engine) -> None:
    _add(clean_index, "shared", "全域內容", _direction(1.0))
    _add(clean_index, "mine", "我的內容", _direction(1.0), tenant_id="tenant-a")
    _add(clean_index, "theirs", "別人的內容", _direction(1.0), tenant_id="tenant-b")
    reranker = ScoresByContent({"全域內容": 0.5, "我的內容": 0.6, "別人的內容": 0.99})

    result = Retriever(clean_index, QueryPointsAt(1.0), reranker).search("內容", "tenant-a")

    assert {chunk.content for chunk in result.chunks} == {"全域內容", "我的內容"}


def test_a_confident_reviewed_answer_outranks_a_higher_scoring_document(
    clean_index: Engine,
) -> None:
    _add(clean_index, "doc", "付款方式文件", _direction(1.0))
    _add(
        clean_index,
        "qa",
        "問：可以貨到付款嗎？\n答：可以。",
        _direction(1.0),
        source_type=SourceType.QA,
    )
    reranker = ScoresByContent({"付款方式文件": 0.95, "問：可以貨到付款嗎？\n答：可以。": 0.9})

    result = Retriever(clean_index, QueryPointsAt(1.0), reranker).search("可以貨到付款嗎")

    assert [chunk.source_type for chunk in result.chunks] == [SourceType.QA, SourceType.DOC]


def test_an_unconfident_reviewed_answer_is_ranked_by_score_alone(clean_index: Engine) -> None:
    _add(clean_index, "doc", "付款方式文件", _direction(1.0))
    _add(
        clean_index,
        "qa",
        "問：可以貨到付款嗎？\n答：可以。",
        _direction(1.0),
        source_type=SourceType.QA,
    )
    reranker = ScoresByContent({"付款方式文件": 0.95, "問：可以貨到付款嗎？\n答：可以。": 0.6})

    result = Retriever(clean_index, QueryPointsAt(1.0), reranker).search("分期付款")

    assert [chunk.source_type for chunk in result.chunks] == [SourceType.DOC, SourceType.QA]


def test_a_reviewed_answer_far_behind_the_best_document_is_ranked_by_score_alone(
    clean_index: Engine,
) -> None:
    _add(clean_index, "doc", "AuroraCare 加購期限文件", _direction(1.0))
    _add(
        clean_index,
        "qa",
        "問：可以加購禮品包裝嗎？\n答：可以。",
        _direction(1.0),
        source_type=SourceType.QA,
    )
    reranker = ScoresByContent(
        {"AuroraCare 加購期限文件": 0.999, "問：可以加購禮品包裝嗎？\n答：可以。": 0.849}
    )

    result = Retriever(clean_index, QueryPointsAt(1.0), reranker).search("還能加購 AuroraCare 嗎")

    assert [chunk.source_type for chunk in result.chunks] == [SourceType.DOC, SourceType.QA]


def test_a_confident_reviewed_answer_with_no_document_in_the_results_comes_first(
    clean_index: Engine,
) -> None:
    _add(
        clean_index,
        "qa-weak",
        "問：可以寄到日本嗎？\n答：不行。",
        _direction(1.0),
        source_type=SourceType.QA,
    )
    _add(
        clean_index,
        "qa-strong",
        "問：可以加購禮品包裝嗎？\n答：可以。",
        _direction(1.0),
        source_type=SourceType.QA,
    )
    reranker = ScoresByContent(
        {"問：可以寄到日本嗎？\n答：不行。": 0.2, "問：可以加購禮品包裝嗎？\n答：可以。": 0.9}
    )

    result = Retriever(clean_index, QueryPointsAt(1.0), reranker).search("可以包裝嗎")

    assert [chunk.chunk_id for chunk in result.chunks] == ["qa-strong", "qa-weak"]


def test_question_variants_of_one_answer_appear_once(clean_index: Engine) -> None:
    answer = "問：可以貨到付款嗎？\n答：可以。"
    for index, variant in enumerate(["可以貨到付款嗎？", "能不能貨到付款"]):
        _add(
            clean_index,
            f"qa{index}",
            answer,
            _direction(1.0),
            doc_id="qa/1",
            source_type=SourceType.QA,
            embedded_text=variant,
        )
    reranker = ScoresByContent({answer: 0.8})

    result = Retriever(clean_index, QueryPointsAt(1.0), reranker).search("貨到付款")

    assert [chunk.content for chunk in result.chunks] == [answer]


def test_an_empty_index_returns_nothing_and_a_zero_top_score(clean_index: Engine) -> None:
    reranker = ScoresByContent({})

    result = Retriever(clean_index, QueryPointsAt(1.0), reranker).search("任何問題")

    assert result.chunks == []
    assert result.top_score == 0.0
    assert reranker.calls == 0


def test_reranker_sends_one_query_with_every_document() -> None:
    sent: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append({"path": request.url.path, **json.loads(request.content)})
        return httpx.Response(200, json={"scores": [0.1, 0.9]})

    client = httpx.Client(base_url="https://rerank.test", transport=httpx.MockTransport(handler))

    scores = DeepInfraReranker("key", "org/model", client=client).score("問題", ["甲", "乙"])

    assert scores == [0.1, 0.9]
    assert sent == [
        {"path": "/v1/inference/org/model", "queries": ["問題"], "documents": ["甲", "乙"]}
    ]


def test_reranker_refuses_a_score_list_of_the_wrong_length() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"scores": [0.1]})

    client = httpx.Client(base_url="https://rerank.test", transport=httpx.MockTransport(handler))

    with pytest.raises(DeepInfraError, match="2 documents"):
        DeepInfraReranker("key", "org/model", client=client).score("問題", ["甲", "乙"])


@pytest.mark.skipif(LIVE_KEY is None, reason="DEEPINFRA_API_KEY is not set")
def test_live_reranker_prefers_the_warranty_text_for_a_warranty_question() -> None:
    assert LIVE_KEY is not None
    reranker = DeepInfraReranker(LIVE_KEY, "Qwen/Qwen3-Reranker-4B")

    shipping, warranty = reranker.score(
        "耳機壞了可以免費修嗎", ["單筆訂單滿額免運費。", "耳機類產品保固一年，自發票日起算。"]
    )

    assert warranty > shipping
    assert 0.0 <= shipping <= 1.0
