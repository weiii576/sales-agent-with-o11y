import uuid
from pathlib import Path

import pytest
from sales_core.db.models import Chunk, QaEntry, QaStatus, SourceType
from sales_core.fixes.answers import AnswerIndex, AnswerWouldRegressError, approve_answer
from sales_core.fixes.approval_check import (
    ApprovalCheck,
    ApprovalCheckUnavailableError,
    DisplacedQuestion,
    GoldenQuestion,
    load_golden_questions,
)
from sales_core.retrieval.search import RetrievalConfig, Retriever
from sales_core.testing import ScoresByContent, VectorsByText, direction
from sqlalchemy import Engine, insert, select

CARE_DOC = "kb/policies/aurora-care.md"
CARE_PASSAGE = "AuroraCare 須於購買商品後 30 天內加購。"
CARE_QUESTION = GoldenQuestion("G32", "還能加購 AuroraCare 嗎？", frozenset({CARE_DOC}))
GIFT_PASSAGE = "問：可以加購禮品包裝嗎？\n答：可以，每件 50 元。"
EMBEDDER = VectorsByText({}, default=direction(1.0))


def _document(engine: Engine, chunk_id: str, doc_id: str, content: str) -> None:
    with engine.begin() as connection:
        connection.execute(
            insert(Chunk).values(
                chunk_id=chunk_id,
                doc_id=doc_id,
                source_type=SourceType.DOC,
                ordinal=0,
                embedded_text=content,
                content=content,
                embedding=direction(1.0),
                content_hash=chunk_id,
                source_version="test",
            )
        )


def _draft(engine: Engine) -> QaEntry:
    entry_id = uuid.uuid4()
    with engine.begin() as connection:
        connection.execute(
            insert(QaEntry).values(
                id=entry_id,
                question_variants=["可以加購禮品包裝嗎？", "能幫忙包裝嗎"],
                answer="可以，每件 50 元。",
                created_by="bridge",
            )
        )
        row = connection.execute(select(QaEntry).where(QaEntry.id == entry_id)).one()
    return QaEntry(**row._mapping)


def _check(
    engine: Engine, scores: dict[str, float], config: RetrievalConfig | None = None
) -> ApprovalCheck:
    reranker = ScoresByContent(scores)
    return ApprovalCheck(Retriever(engine, EMBEDDER, reranker, config), reranker, [CARE_QUESTION])


def test_a_draft_that_would_come_first_on_another_question_is_reported(
    clean_index: Engine,
) -> None:
    _document(clean_index, "care", CARE_DOC, CARE_PASSAGE)
    check = _check(clean_index, {CARE_PASSAGE: 0.93, GIFT_PASSAGE: 0.88})

    assert check.displaced_by(_draft(clean_index)) == [
        DisplacedQuestion("G32", "還能加購 AuroraCare 嗎？", rank_before=1, rank_after=2)
    ]


def test_a_draft_far_behind_the_right_document_displaces_nothing(clean_index: Engine) -> None:
    _document(clean_index, "care", CARE_DOC, CARE_PASSAGE)
    check = _check(clean_index, {CARE_PASSAGE: 0.999, GIFT_PASSAGE: 0.849})

    assert check.displaced_by(_draft(clean_index)) == []


def test_a_draft_that_pushes_the_right_document_out_of_the_results_is_reported(
    clean_index: Engine,
) -> None:
    _document(clean_index, "other", "kb/policies/promotions.md", "加購價活動說明")
    _document(clean_index, "care", CARE_DOC, CARE_PASSAGE)
    check = _check(
        clean_index,
        {"加購價活動說明": 0.7, CARE_PASSAGE: 0.6, GIFT_PASSAGE: 0.65},
        RetrievalConfig(result_count=2),
    )

    assert check.displaced_by(_draft(clean_index)) == [
        DisplacedQuestion("G32", "還能加購 AuroraCare 嗎？", rank_before=2, rank_after=None)
    ]


def test_a_question_the_index_already_misses_is_not_blamed_on_the_draft(
    clean_index: Engine,
) -> None:
    _document(clean_index, "other", "kb/policies/promotions.md", "加購價活動說明")
    check = _check(clean_index, {"加購價活動說明": 0.7, GIFT_PASSAGE: 0.95})

    assert check.displaced_by(_draft(clean_index)) == []


def test_a_failing_model_call_is_reported_as_unavailable_not_as_a_regression(
    clean_index: Engine,
) -> None:
    class Busy:
        def score(self, query: str, documents: object) -> list[float]:
            raise RuntimeError("HTTP 429")

    _document(clean_index, "care", CARE_DOC, CARE_PASSAGE)
    check = ApprovalCheck(Retriever(clean_index, EMBEDDER, Busy()), Busy(), [CARE_QUESTION])

    with pytest.raises(ApprovalCheckUnavailableError, match="RuntimeError"):
        check.displaced_by(_draft(clean_index))


def test_a_refused_approval_leaves_the_draft_and_the_index_as_they_were(
    clean_index: Engine, tmp_path: Path
) -> None:
    _document(clean_index, "care", CARE_DOC, CARE_PASSAGE)
    draft = _draft(clean_index)
    index = AnswerIndex(
        clean_index,
        EMBEDDER,
        tmp_path,
        "test",
        _check(clean_index, {CARE_PASSAGE: 0.93, GIFT_PASSAGE: 0.88}),
    )

    with pytest.raises(AnswerWouldRegressError, match="G32"):
        approve_answer(index, draft.id, "weiii576")

    with clean_index.connect() as connection:
        status = connection.execute(select(QaEntry.status).where(QaEntry.id == draft.id)).scalar()
        doc_ids = set(connection.execute(select(Chunk.doc_id)).scalars())
    assert status is QaStatus.DRAFT
    assert doc_ids == {CARE_DOC}


def test_golden_questions_come_from_the_golden_file_and_the_regression_folder(
    tmp_path: Path,
) -> None:
    (tmp_path / "regression").mkdir()
    (tmp_path / "golden.yaml").write_text(
        "- id: G01\n  question: 耳機保固多久\n  expected_doc_ids: [kb/a.md]\n", encoding="utf-8"
    )
    (tmp_path / "regression" / "R-1.yaml").write_text(
        "id: R-1\nquestion: 可以貨到付款嗎\nexpected_doc_ids: [qa/1]\n", encoding="utf-8"
    )
    (tmp_path / "regression" / "R-2.yaml").write_text(
        "id: R-2\nquestion: 沒有預期文件的題目\nexpected_doc_ids: []\n", encoding="utf-8"
    )

    assert load_golden_questions(tmp_path) == [
        GoldenQuestion("G01", "耳機保固多久", frozenset({"kb/a.md"})),
        GoldenQuestion("R-1", "可以貨到付款嗎", frozenset({"qa/1"})),
    ]
