import enum
import uuid
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from langsmith.utils import LangSmithNotFoundError
from sqlalchemy import Row

from sales_core.agent.text import mask_contact_details
from sales_core.db.models import FailureType, ReviewSource
from sales_core.feedback.langsmith import Tracing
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
ADMIN_REVIEW_MARKER = "後台審核"
_WRONG_LABEL = "是"
_NOT_WRONG_LABEL = "否"
_FAILURE_TYPE_NUMBER = {
    FailureType(letter): number for number, letter in enumerate(FAILURE_TYPES, start=1)
}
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
    id: uuid.UUID | None = None

    @property
    def mirrors_an_admin_review(self) -> bool:
        return self.id == mirror_feedback_id(self.run_id, self.key)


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
class ByAdmin:
    login: str
    spot_check: bool = False


@dataclass(frozen=True)
class Imported:
    simulated: bool


type Origin = ByAdmin | Imported


@dataclass(frozen=True)
class RecordedReview:
    id: uuid.UUID
    run_id: uuid.UUID
    reviewed_at: datetime
    finding: WrongAnswer | None
    origin: Origin

    @property
    def source(self) -> ReviewSource:
        match self.origin:
            case ByAdmin():
                return ReviewSource.ADMIN
            case Imported(simulated=True):
                return ReviewSource.SIMULATOR
            case Imported():
                return ReviewSource.LANGSMITH

    @property
    def simulated(self) -> bool:
        return self.source is ReviewSource.SIMULATOR

    @property
    def reviewed_by(self) -> str | None:
        return self.origin.login if isinstance(self.origin, ByAdmin) else None

    @property
    def spot_check(self) -> bool:
        return isinstance(self.origin, ByAdmin) and self.origin.spot_check


def recorded_review(row: Row[Any]) -> RecordedReview:
    origin: Origin = (
        ByAdmin(row.reviewed_by, row.spot_check)
        if row.source is ReviewSource.ADMIN
        else Imported(simulated=row.source is ReviewSource.SIMULATOR)
    )
    return RecordedReview(
        id=row.id,
        run_id=row.run_id,
        reviewed_at=row.reviewed_at,
        finding=(
            WrongAnswer(row.failure_type, row.correction, row.expected_doc)
            if row.is_wrong
            else None
        ),
        origin=origin,
    )


def mirror_feedback_id(run_id: uuid.UUID, key: str) -> uuid.UUID:
    return uuid.uuid5(run_id, f"admin-review:{key}")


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
    latest: dict[tuple[uuid.UUID, bool], dict[str, FeedbackRecord]] = defaultdict(dict)
    for record in records:
        if record.key not in REVIEW_KEYS or record.mirrors_an_admin_review:
            continue
        written_by = (record.run_id, _is_simulated(record))
        held = latest[written_by].get(record.key)
        if held is None or record.modified_at > held.modified_at:
            latest[written_by][record.key] = record
    reviews: list[Review] = []
    incomplete: list[IncompleteReview] = []
    for (run_id, simulated), by_key in latest.items():
        verdict = by_key.get(IS_WRONG)
        if verdict is None:
            incomplete.append(IncompleteReview(run_id, "the review has no is_wrong value"))
            continue
        reviewed_at = max(record.modified_at for record in by_key.values())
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


class ReviewFeed(Protocol):
    def reviews(self) -> ReviewBatch: ...


class TraceLinks(Protocol):
    def trace_url(self, run_id: uuid.UUID) -> str | None: ...


class ReviewMirror(Protocol):
    def mirror(self, review: RecordedReview) -> None: ...


class ReviewQueueItems(Protocol):
    def remove(self, run_id: uuid.UUID) -> None: ...


class StatusSink(Protocol):
    def report(
        self, run_id: uuid.UUID, revision: int, status: FixStatus, detail: str | None
    ) -> None: ...


class DiscardingStatusSink:
    def report(
        self, run_id: uuid.UUID, revision: int, status: FixStatus, detail: str | None
    ) -> None:
        return None


@dataclass(frozen=True)
class MirroredValue:
    score: float | None
    value: str


def mirrored_values(finding: WrongAnswer | None) -> dict[str, MirroredValue | None]:
    if finding is None:
        return {
            IS_WRONG: MirroredValue(0, _NOT_WRONG_LABEL),
            FAILURE_TYPE: None,
            CORRECTION: None,
            EXPECTED_DOC: None,
        }
    return {
        IS_WRONG: MirroredValue(1, _WRONG_LABEL),
        FAILURE_TYPE: MirroredValue(
            _FAILURE_TYPE_NUMBER[finding.failure_type], finding.failure_type.value
        ),
        CORRECTION: (
            MirroredValue(None, mask_contact_details(finding.correction))
            if finding.correction
            else None
        ),
        EXPECTED_DOC: MirroredValue(None, finding.expected_doc) if finding.expected_doc else None,
    }


def admin_review_comment(reviewer: ByAdmin) -> str:
    kind = "隨機抽查" if reviewer.spot_check else "被標記的對話"
    return f"{ADMIN_REVIEW_MARKER}：{reviewer.login} 在後台審核（{kind}）。"


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


class LangSmithReviews:
    def __init__(self, tracing: Tracing, queue: ReviewQueueItems | None = None) -> None:
        self._tracing = tracing
        self._queue = queue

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
                id=uuid.UUID(str(feedback.id)),
            )
            for feedback in self._tracing.client.list_feedback(feedback_key=list(REVIEW_KEYS))
            if feedback.run_id is not None and feedback.session_id == project_id
        )

    def trace_url(self, run_id: uuid.UUID) -> str | None:
        return self._tracing.trace_url(run_id)

    def mirror(self, review: RecordedReview) -> None:
        assert isinstance(review.origin, ByAdmin), "only a review made in the console is mirrored"
        comment = admin_review_comment(review.origin)
        for key, mirrored in mirrored_values(review.finding).items():
            feedback_id = mirror_feedback_id(review.run_id, key)
            if mirrored is None:
                self._delete(feedback_id)
                continue
            self._tracing.client.create_feedback(
                key=key,
                score=mirrored.score,
                value=mirrored.value,
                comment=comment,
                trace_id=review.run_id,
                session_id=self._tracing.project_id,
                feedback_id=feedback_id,
                feedback_source_type="api",
                extend_trace_retention=False,
            )
        if self._queue is not None:
            self._queue.remove(review.run_id)

    def _delete(self, feedback_id: uuid.UUID) -> None:
        try:
            self._tracing.client.delete_feedback(feedback_id)
        except LangSmithNotFoundError:
            return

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
