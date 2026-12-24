import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Engine, Row, func, null, or_, select, update
from sqlalchemy.dialects.postgresql import insert

from sales_core.db.models import CaseState, FailureType, ReviewCaseRow, ReviewRequest, ReviewRow
from sales_core.fixes.case import (
    AnswerFix,
    Approved,
    Confirmed,
    DocumentEdit,
    DocumentFix,
    FixTarget,
    Indexed,
    Progress,
    Proposed,
    Returned,
    ReviewCase,
    Ticketed,
    Verification,
    Verified,
)
from sales_core.fixes.reviews import RecordedReview, WrongAnswer, recorded_review

_STEP_COLUMN = {
    CaseState.CONFIRMED: ReviewCaseRow.confirmed_at,
    CaseState.PROPOSED: ReviewCaseRow.proposed_at,
    CaseState.APPROVED: ReviewCaseRow.approved_at,
    CaseState.INDEXED: ReviewCaseRow.indexed_at,
    CaseState.VERIFIED: ReviewCaseRow.verified_at,
    CaseState.RETURNED: ReviewCaseRow.returned_at,
    CaseState.TICKETED: ReviewCaseRow.ticketed_at,
}


class StaleCaseError(RuntimeError):
    pass


@dataclass(frozen=True)
class CaseRecord:
    case: ReviewCase
    review: RecordedReview
    flagged_at: datetime | None
    reviewed_at: datetime
    reached_at: dict[CaseState, datetime]
    waits_for_github: bool
    gates: tuple[dict[str, Any], ...]
    regression_pull_request_url: str | None

    @property
    def state_since(self) -> datetime:
        return self.reached_at[self.case.state]


def _fix(row: Row[Any]) -> FixTarget:
    if row.failure_type is FailureType.KNOWLEDGE_GAP:
        return AnswerFix(row.qa_entry_id)
    return DocumentFix(DocumentEdit.model_validate(row.document_edit), row.pull_request_url)


def _verification(row: Row[Any]) -> Verification | None:
    return None if row.verification is None else Verification.model_validate(row.verification)


def _progress(row: Row[Any]) -> Progress:
    match row.state:
        case CaseState.CONFIRMED:
            edit = row.document_edit
            return Confirmed(None if edit is None else DocumentEdit.model_validate(edit))
        case CaseState.PROPOSED:
            return Proposed(_fix(row))
        case CaseState.APPROVED:
            return Approved(_fix(row))
        case CaseState.INDEXED:
            return Indexed(_fix(row))
        case CaseState.VERIFIED:
            return Verified(_fix(row), Verification.model_validate(row.verification))
        case CaseState.RETURNED:
            return Returned(row.returned_reason, _verification(row))
        case CaseState.TICKETED:
            return Ticketed(row.issue_url)
    raise ValueError(f"unknown case state {row.state!r}")


def _case(row: Row[Any]) -> ReviewCase:
    return ReviewCase(
        run_id=row.run_id,
        revision=row.revision,
        failure_type=row.failure_type,
        correction=row.correction,
        expected_doc=row.expected_doc,
        trace_url=row.trace_url,
        cited_doc_ids=tuple(row.cited_doc_ids),
        question=row.question,
        progress=_progress(row),
        simulated_review=row.simulated_review,
    )


def _record(row: Row[Any], review: RecordedReview) -> CaseRecord:
    reached = {state: getattr(row, column.key) for state, column in _STEP_COLUMN.items()}
    return CaseRecord(
        case=_case(row),
        review=review,
        flagged_at=row.flagged_at,
        reviewed_at=row.reviewed_at,
        reached_at={state: at for state, at in reached.items() if at is not None},
        waits_for_github=row.waits_for_github,
        gates=tuple(row.gates or ()),
        regression_pull_request_url=row.regression_pull_request_url,
    )


def _fix_columns(fix: FixTarget) -> dict[str, Any]:
    if isinstance(fix, AnswerFix):
        return {"qa_entry_id": fix.qa_entry_id}
    return {
        "document_edit": fix.edit.model_dump(mode="json"),
        "pull_request_url": fix.pull_request_url,
        "regression_pull_request_url": fix.pull_request_url,
    }


def _progress_columns(progress: Progress) -> dict[str, Any]:
    match progress:
        case Confirmed(edit=edit):
            return {"document_edit": null() if edit is None else edit.model_dump(mode="json")}
        case Proposed(fix=fix) | Approved(fix=fix) | Indexed(fix=fix):
            return _fix_columns(fix)
        case Verified(fix=fix, verification=verification):
            return {**_fix_columns(fix), "verification": verification.model_dump(mode="json")}
        case Returned(reason=reason, verification=verification):
            columns: dict[str, Any] = {"returned_reason": reason}
            if verification is not None:
                columns["verification"] = verification.model_dump(mode="json")
            return columns
        case Ticketed(issue_url=issue_url):
            return {"issue_url": issue_url}


class ReviewCaseStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def flagged_at(self, run_id: uuid.UUID) -> datetime | None:
        with self._engine.connect() as connection:
            return connection.execute(
                select(ReviewRequest.requested_at).where(ReviewRequest.run_id == run_id)
            ).scalar_one_or_none()

    def get(self, run_id: uuid.UUID) -> ReviewCase | None:
        with self._engine.connect() as connection:
            row = connection.execute(
                select(ReviewCaseRow).where(ReviewCaseRow.run_id == run_id)
            ).first()
        return None if row is None else _case(row)

    def run_ids(self) -> list[uuid.UUID]:
        with self._engine.connect() as connection:
            return list(
                connection.execute(
                    select(ReviewCaseRow.run_id).order_by(
                        ReviewCaseRow.confirmed_at, ReviewCaseRow.run_id
                    )
                ).scalars()
            )

    def cases(self) -> list[ReviewCase]:
        with self._engine.connect() as connection:
            rows = connection.execute(
                select(ReviewCaseRow).order_by(ReviewCaseRow.confirmed_at, ReviewCaseRow.run_id)
            ).all()
        return [_case(row) for row in rows]

    def records(self) -> list[CaseRecord]:
        with self._engine.connect() as connection:
            rows = connection.execute(
                select(ReviewCaseRow).order_by(
                    ReviewCaseRow.confirmed_at.desc(), ReviewCaseRow.run_id
                )
            ).all()
            reviews = {
                row.id: recorded_review(row)
                for row in connection.execute(
                    select(ReviewRow).where(ReviewRow.id.in_(select(ReviewCaseRow.review_id)))
                )
            }
        return [_record(row, reviews[row.review_id]) for row in rows]

    def record(self, run_id: uuid.UUID) -> CaseRecord | None:
        with self._engine.connect() as connection:
            row = connection.execute(
                select(ReviewCaseRow).where(ReviewCaseRow.run_id == run_id)
            ).first()
            if row is None:
                return None
            review = connection.execute(
                select(ReviewRow).where(ReviewRow.id == row.review_id)
            ).one()
        return _record(row, recorded_review(review))

    def open(
        self,
        review: RecordedReview,
        finding: WrongAnswer,
        *,
        trace_url: str | None,
        cited_doc_ids: Sequence[str],
    ) -> bool:
        statement = insert(ReviewCaseRow).values(
            run_id=review.run_id,
            review_id=review.id,
            failure_type=finding.failure_type,
            correction=finding.correction,
            expected_doc=finding.expected_doc,
            trace_url=trace_url,
            cited_doc_ids=list(cited_doc_ids),
            flagged_at=self.flagged_at(review.run_id),
            reviewed_at=review.reviewed_at,
            simulated_review=review.simulated,
        )
        opened = statement.on_conflict_do_nothing().returning(ReviewCaseRow.run_id)
        with self._engine.begin() as connection:
            return connection.execute(opened).first() is not None

    def revise_if_reviewed_again(self, review: RecordedReview, finding: WrongAnswer) -> bool:
        statement = (
            update(ReviewCaseRow)
            .where(
                ReviewCaseRow.run_id == review.run_id,
                ReviewCaseRow.state.in_([CaseState.RETURNED, CaseState.CONFIRMED]),
                ReviewCaseRow.reviewed_at < review.reviewed_at,
                or_(
                    ReviewCaseRow.returned_at.is_(None),
                    ReviewCaseRow.returned_at < review.reviewed_at,
                ),
            )
            .values(
                state=CaseState.CONFIRMED,
                revision=ReviewCaseRow.revision + 1,
                review_id=review.id,
                failure_type=finding.failure_type,
                correction=finding.correction,
                expected_doc=finding.expected_doc,
                reviewed_at=review.reviewed_at,
                simulated_review=review.simulated,
                confirmed_at=func.now(),
                waits_for_github=False,
                document_edit=null(),
                qa_entry_id=None,
                pull_request_url=None,
                issue_url=None,
                regression_branch=None,
                regression_pull_request_url=None,
                returned_reason=None,
                verification=null(),
                gates=null(),
                proposed_at=None,
                approved_at=None,
                indexed_at=None,
                verified_at=None,
                returned_at=None,
            )
        )
        with self._engine.begin() as connection:
            return connection.execute(statement).rowcount == 1

    def withdraw_if_judged_not_wrong(self, review: RecordedReview, reason: str) -> bool:
        statement = (
            update(ReviewCaseRow)
            .where(
                ReviewCaseRow.run_id == review.run_id,
                ReviewCaseRow.state == CaseState.CONFIRMED,
                ReviewCaseRow.reviewed_at < review.reviewed_at,
            )
            .values(
                state=CaseState.RETURNED,
                review_id=review.id,
                reviewed_at=review.reviewed_at,
                simulated_review=review.simulated,
                returned_reason=reason,
                returned_at=func.now(),
                waits_for_github=False,
                document_edit=null(),
            )
        )
        with self._engine.begin() as connection:
            return connection.execute(statement).rowcount == 1

    def mark_waiting_for_github(self, case: ReviewCase) -> None:
        with self._engine.begin() as connection:
            connection.execute(
                update(ReviewCaseRow)
                .where(
                    ReviewCaseRow.run_id == case.run_id,
                    ReviewCaseRow.state == case.state,
                    ReviewCaseRow.revision == case.revision,
                )
                .values(waits_for_github=True)
            )

    def save_question(self, case: ReviewCase, question: str) -> None:
        with self._engine.begin() as connection:
            connection.execute(
                update(ReviewCaseRow)
                .where(ReviewCaseRow.run_id == case.run_id, ReviewCaseRow.question.is_(None))
                .values(question=question)
            )

    def save_drafted_edit(self, case: ReviewCase, edit: DocumentEdit) -> None:
        with self._engine.begin() as connection:
            connection.execute(
                update(ReviewCaseRow)
                .where(
                    ReviewCaseRow.run_id == case.run_id,
                    ReviewCaseRow.state == CaseState.CONFIRMED,
                    ReviewCaseRow.revision == case.revision,
                )
                .values(document_edit=edit.model_dump(mode="json"))
            )

    def save(self, before: ReviewCase, after: ReviewCase, *, at: datetime | None = None) -> None:
        values = _progress_columns(after.progress)
        if after.state is not before.state:
            values["state"] = after.state
            values["waits_for_github"] = False
            values[_STEP_COLUMN[after.state].key] = at or func.now()
        statement = (
            update(ReviewCaseRow)
            .where(
                ReviewCaseRow.run_id == before.run_id,
                ReviewCaseRow.state == before.state,
                ReviewCaseRow.revision == before.revision,
            )
            .values(**values)
        )
        with self._engine.begin() as connection:
            if connection.execute(statement).rowcount != 1:
                raise StaleCaseError(f"case {before.run_id} changed underneath this run")

    def save_gates(self, run_ids: Collection[uuid.UUID], gates: list[dict[str, Any]]) -> None:
        with self._engine.begin() as connection:
            connection.execute(
                update(ReviewCaseRow).where(ReviewCaseRow.run_id.in_(run_ids)).values(gates=gates)
            )

    def assign_regression_branch(self, branch: str) -> None:
        with self._engine.begin() as connection:
            connection.execute(
                update(ReviewCaseRow)
                .where(
                    ReviewCaseRow.regression_branch.is_(None),
                    ReviewCaseRow.regression_pull_request_url.is_(None),
                    ReviewCaseRow.question.is_not(None),
                    ReviewCaseRow.failure_type != FailureType.CONTENT_ERROR,
                    ReviewCaseRow.state.not_in([CaseState.CONFIRMED, CaseState.RETURNED]),
                )
                .values(regression_branch=branch)
            )

    def unpublished_regression_batches(self) -> dict[str, list[ReviewCase]]:
        with self._engine.connect() as connection:
            rows = connection.execute(
                select(ReviewCaseRow)
                .where(
                    ReviewCaseRow.regression_branch.is_not(None),
                    ReviewCaseRow.regression_pull_request_url.is_(None),
                )
                .order_by(ReviewCaseRow.confirmed_at, ReviewCaseRow.run_id)
            ).all()
        batches: dict[str, list[ReviewCase]] = {}
        for row in rows:
            batches.setdefault(row.regression_branch, []).append(_case(row))
        return batches

    def save_regression_pull_request(self, branch: str, url: str) -> None:
        with self._engine.begin() as connection:
            connection.execute(
                update(ReviewCaseRow)
                .where(ReviewCaseRow.regression_branch == branch)
                .values(regression_pull_request_url=url)
            )
