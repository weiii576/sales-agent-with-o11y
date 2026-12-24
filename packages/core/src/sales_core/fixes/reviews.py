import enum
import uuid
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from sales_core.db.models import FailureType
from sales_core.feedback.langsmith import Tracing, run_on_langsmith_loop
from sales_core.feedback.review_setup import (
    CORRECTION,
    EXPECTED_DOC,
    FAILURE_TYPE,
    FAILURE_TYPES,
    IS_WRONG,
    KB_FIX_STATUS,
)

REVIEW_KEYS = (IS_WRONG, FAILURE_TYPE, CORRECTION, EXPECTED_DOC)
SIMULATED_REVIEW_MARKER = "模擬審核"
_WRONG_LABEL = "是"
_FAILURE_TYPE_BY_NUMBER = {
    number: FailureType(letter) for number, letter in enumerate(FAILURE_TYPES, start=1)
}


class FixStatus(enum.StrEnum):
    PROPOSED = "proposed"
    APPROVED = "approved"
    INDEXED = "indexed"
    VERIFIED = "verified"
    RETURNED = "returned"
    TICKETED = "ticketed"


@dataclass(frozen=True)
class FeedbackRecord:
    run_id: uuid.UUID
    key: str
    score: float | None
    value: object
    modified_at: datetime
    comment: str | None = None


@dataclass(frozen=True)
class WrongAnswer:
    failure_type: FailureType
    correction: str | None
    expected_doc: str | None


@dataclass(frozen=True)
class Review:
    run_id: uuid.UUID
    reviewed_at: datetime
    finding: WrongAnswer | None
    simulated: bool = False


@dataclass(frozen=True)
class IncompleteReview:
    run_id: uuid.UUID
    problem: str


@dataclass(frozen=True)
class ReviewBatch:
    reviews: tuple[Review, ...]
    incomplete: tuple[IncompleteReview, ...]


def _text(record: FeedbackRecord | None) -> str | None:
    if record is None or not isinstance(record.value, str):
        return None
    return record.value.strip() or None


def _is_simulated(record: FeedbackRecord) -> bool:
    return (record.comment or "").startswith(SIMULATED_REVIEW_MARKER)


def _is_wrong(record: FeedbackRecord) -> bool:
    return record.score == 1 or record.value == _WRONG_LABEL


def _failure_type(record: FeedbackRecord | None) -> FailureType | None:
    if record is None:
        return None
    if isinstance(record.value, str) and record.value.strip()[:1] in FailureType:
        return FailureType(record.value.strip()[:1])
    if record.score is not None and record.score in _FAILURE_TYPE_BY_NUMBER:
        return _FAILURE_TYPE_BY_NUMBER[int(record.score)]
    return None


def parse_reviews(records: Iterable[FeedbackRecord]) -> ReviewBatch:
    latest: dict[uuid.UUID, dict[str, FeedbackRecord]] = defaultdict(dict)
    for record in records:
        if record.key not in REVIEW_KEYS:
            continue
        held = latest[record.run_id].get(record.key)
        if held is None or record.modified_at > held.modified_at:
            latest[record.run_id][record.key] = record
    reviews: list[Review] = []
    incomplete: list[IncompleteReview] = []
    for run_id, by_key in latest.items():
        verdict = by_key.get(IS_WRONG)
        if verdict is None:
            incomplete.append(IncompleteReview(run_id, "the review has no is_wrong value"))
            continue
        reviewed_at = max(record.modified_at for record in by_key.values())
        simulated = any(_is_simulated(record) for record in by_key.values())
        if not _is_wrong(verdict):
            reviews.append(Review(run_id, reviewed_at, None, simulated))
            continue
        failure_type = _failure_type(by_key.get(FAILURE_TYPE))
        if failure_type is None:
            incomplete.append(
                IncompleteReview(run_id, "is_wrong is yes but failure_type is missing or unknown")
            )
            continue
        reviews.append(
            Review(
                run_id,
                reviewed_at,
                WrongAnswer(
                    failure_type, _text(by_key.get(CORRECTION)), _text(by_key.get(EXPECTED_DOC))
                ),
                simulated,
            )
        )
    reviews.sort(key=lambda review: (review.reviewed_at, str(review.run_id)))
    return ReviewBatch(tuple(reviews), tuple(incomplete))


class ReviewSource(Protocol):
    def reviews(self) -> ReviewBatch: ...

    def trace_url(self, run_id: uuid.UUID) -> str: ...


class StatusSink(Protocol):
    def report(
        self, run_id: uuid.UUID, revision: int, status: FixStatus, detail: str | None
    ) -> None: ...


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


class LangSmithReviews:
    def __init__(self, tracing: Tracing) -> None:
        self._tracing = tracing

    def reviews(self) -> ReviewBatch:
        project_id = self._tracing.project_id
        return parse_reviews(
            FeedbackRecord(
                run_id=uuid.UUID(str(feedback.run_id)),
                key=feedback.key,
                score=None if feedback.score is None else float(feedback.score),
                value=feedback.value,
                modified_at=_aware(feedback.modified_at),
                comment=feedback.comment,
            )
            for feedback in self._tracing.client.list_feedback(feedback_key=list(REVIEW_KEYS))
            if feedback.run_id is not None and feedback.session_id == project_id
        )

    def trace_url(self, run_id: uuid.UUID) -> str:
        response = run_on_langsmith_loop(
            self._tracing.client.runs.get_url(
                str(run_id), project_id=str(self._tracing.project_id), trace_id=str(run_id)
            )
        )
        if not response.url:
            raise ValueError(f"LangSmith returned no URL for run {run_id}")
        return response.url

    def report(
        self, run_id: uuid.UUID, revision: int, status: FixStatus, detail: str | None
    ) -> None:
        self._tracing.client.create_feedback(
            key=KB_FIX_STATUS,
            score=list(FixStatus).index(status),
            value=status.value,
            comment=detail,
            trace_id=run_id,
            session_id=self._tracing.project_id,
            feedback_id=uuid.uuid5(run_id, f"{KB_FIX_STATUS}:{revision}:{status}"),
            feedback_source_type="api",
            extend_trace_retention=False,
        )
