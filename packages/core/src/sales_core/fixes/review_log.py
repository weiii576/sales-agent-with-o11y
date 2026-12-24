import enum
import uuid

from sqlalchemy import Engine, func, or_, select, update
from sqlalchemy.dialects.postgresql import distinct_on, insert

from sales_core.db.models import ReviewRequest, ReviewRow, ReviewSource
from sales_core.feedback.turns import reviewed_turn
from sales_core.fixes.reviews import (
    RecordedReview,
    Review,
    TraceLinks,
    WrongAnswer,
    recorded_review,
)
from sales_core.fixes.store import ReviewCaseStore

LATEST_FIRST = (ReviewRow.reviewed_at.desc(), ReviewRow.recorded_at.desc(), ReviewRow.id)
NOT_WRONG_REASON = "the latest review says the answer is not wrong"


def _finding_columns(finding: WrongAnswer | None) -> dict[str, object]:
    if finding is None:
        return {"is_wrong": False}
    return {
        "is_wrong": True,
        "failure_type": finding.failure_type,
        "correction": finding.correction,
        "expected_doc": finding.expected_doc,
    }


class ReviewLog:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def record_admin(
        self, run_id: uuid.UUID, finding: WrongAnswer | None, login: str
    ) -> RecordedReview:
        flagged = select(ReviewRequest.run_id).where(ReviewRequest.run_id == run_id).exists()
        statement = (
            insert(ReviewRow)
            .values(
                id=uuid.uuid4(),
                run_id=run_id,
                source=ReviewSource.ADMIN,
                reviewed_by=login,
                spot_check=select(~flagged).scalar_subquery(),
                **_finding_columns(finding),
            )
            .returning(ReviewRow)
        )
        with self._engine.begin() as connection:
            row = connection.execute(statement).one()
            connection.execute(
                update(ReviewRequest)
                .where(ReviewRequest.run_id == run_id)
                .values(reviewed_at=row.reviewed_at)
            )
        return recorded_review(row)

    def record_imported(self, review: Review) -> bool:
        statement = (
            insert(ReviewRow)
            .values(
                id=uuid.uuid4(),
                run_id=review.run_id,
                source=ReviewSource.SIMULATOR if review.simulated else ReviewSource.LANGSMITH,
                reviewed_at=review.reviewed_at,
                **_finding_columns(review.finding),
            )
            .on_conflict_do_nothing(constraint="uq_reviews_run_source_time")
            .returning(ReviewRow.id)
        )
        with self._engine.begin() as connection:
            added = connection.execute(statement).first() is not None
            connection.execute(
                update(ReviewRequest)
                .where(
                    ReviewRequest.run_id == review.run_id,
                    or_(
                        ReviewRequest.reviewed_at.is_(None),
                        ReviewRequest.reviewed_at < review.reviewed_at,
                    ),
                )
                .values(reviewed_at=review.reviewed_at)
            )
        return added

    def current(self, run_id: uuid.UUID) -> RecordedReview | None:
        with self._engine.connect() as connection:
            row = connection.execute(
                select(ReviewRow).where(ReviewRow.run_id == run_id).order_by(*LATEST_FIRST).limit(1)
            ).first()
        return None if row is None else recorded_review(row)

    def current_reviews(self) -> list[RecordedReview]:
        with self._engine.connect() as connection:
            rows = connection.execute(
                select(ReviewRow)
                .ext(distinct_on(ReviewRow.run_id))
                .order_by(ReviewRow.run_id, *LATEST_FIRST)
            ).all()
        return sorted(
            (recorded_review(row) for row in rows),
            key=lambda review: (review.reviewed_at, str(review.run_id)),
        )

    def history(self, run_id: uuid.UUID) -> list[RecordedReview]:
        with self._engine.connect() as connection:
            rows = connection.execute(
                select(ReviewRow).where(ReviewRow.run_id == run_id).order_by(*LATEST_FIRST)
            ).all()
        return [recorded_review(row) for row in rows]

    def not_mirrored(self) -> list[RecordedReview]:
        newest = (
            select(ReviewRow.id)
            .where(ReviewRow.source == ReviewSource.ADMIN)
            .ext(distinct_on(ReviewRow.run_id))
            .order_by(ReviewRow.run_id, *LATEST_FIRST)
        )
        with self._engine.connect() as connection:
            rows = connection.execute(
                select(ReviewRow)
                .where(ReviewRow.id.in_(newest), ReviewRow.mirrored_at.is_(None))
                .order_by(ReviewRow.reviewed_at)
            ).all()
        return [recorded_review(row) for row in rows]

    def mark_mirrored(self, review: RecordedReview) -> None:
        with self._engine.begin() as connection:
            connection.execute(
                update(ReviewRow)
                .where(ReviewRow.id == review.id, ReviewRow.mirrored_at.is_(None))
                .values(mirrored_at=func.clock_timestamp())
            )


class Applied(enum.StrEnum):
    OPENED = "opened"
    REVISED = "revised"
    WITHDRAWN = "withdrawn"
    UNCHANGED = "unchanged"


def apply_review(engine: Engine, review: RecordedReview, trace_links: TraceLinks | None) -> Applied:
    store = ReviewCaseStore(engine)
    if review.finding is None:
        withdrawn = store.withdraw_if_judged_not_wrong(review, NOT_WRONG_REASON)
        return Applied.WITHDRAWN if withdrawn else Applied.UNCHANGED
    if store.get(review.run_id) is None:
        turn = reviewed_turn(engine, review.run_id)
        opened = store.open(
            review,
            review.finding,
            trace_url=trace_links.trace_url(review.run_id) if trace_links else None,
            cited_doc_ids=turn.record.source_doc_ids if turn and turn.record else (),
        )
        return Applied.OPENED if opened else Applied.UNCHANGED
    revised = store.revise_if_reviewed_again(review, review.finding)
    return Applied.REVISED if revised else Applied.UNCHANGED
