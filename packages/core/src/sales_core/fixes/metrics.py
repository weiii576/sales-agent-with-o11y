import statistics
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Engine, func, select

from sales_core.db.models import CaseState, FailureType, ReviewCaseRow, ReviewRequest


@dataclass(frozen=True)
class LoopMetrics:
    failure_types: dict[FailureType, int]
    states: dict[CaseState, int]
    review_backlog: int
    oldest_unreviewed_at: datetime | None
    verified: int
    median_lead_time_days: float | None
    recurred: int

    @property
    def recurrence_rate(self) -> float | None:
        return self.recurred / self.verified if self.verified else None


def _fixed_source(qa_entry_id: uuid.UUID | None, document_edit: dict[str, Any] | None) -> str:
    if qa_entry_id is not None:
        return f"qa/{qa_entry_id}"
    assert document_edit is not None, "a verified case holds an answer or a document edit"
    return str(document_edit["doc_id"])


def loop_metrics(engine: Engine) -> LoopMetrics:
    with engine.connect() as connection:
        cases = connection.execute(
            select(
                ReviewCaseRow.failure_type,
                ReviewCaseRow.state,
                ReviewCaseRow.flagged_at,
                ReviewCaseRow.reviewed_at,
                ReviewCaseRow.verified_at,
                ReviewCaseRow.qa_entry_id,
                ReviewCaseRow.document_edit,
                ReviewCaseRow.cited_doc_ids,
            )
        ).all()
        backlog, oldest = connection.execute(
            select(func.count(), func.min(ReviewRequest.requested_at)).where(
                ReviewRequest.reviewed_at.is_(None)
            )
        ).one()

    failure_types = {kind: sum(case.failure_type is kind for case in cases) for kind in FailureType}
    states = {state: sum(case.state is state for case in cases) for state in CaseState}
    verified = [case for case in cases if case.state is CaseState.VERIFIED]
    lead_times = [
        (case.verified_at - (case.flagged_at or case.reviewed_at)).total_seconds() / 86400
        for case in verified
    ]

    recurred = sum(
        any(
            _fixed_source(fixed.qa_entry_id, fixed.document_edit) in later.cited_doc_ids
            and (later.flagged_at or later.reviewed_at) > fixed.verified_at
            for later in cases
        )
        for fixed in verified
    )
    return LoopMetrics(
        failure_types=failure_types,
        states=states,
        review_backlog=backlog,
        oldest_unreviewed_at=oldest,
        verified=len(verified),
        median_lead_time_days=statistics.median(lead_times) if lead_times else None,
        recurred=recurred,
    )


def describe_metrics(metrics: LoopMetrics) -> str:
    types = "  ".join(f"{kind.value} {count}" for kind, count in metrics.failure_types.items())
    states = "  ".join(f"{state.value} {count}" for state, count in metrics.states.items() if count)
    lead = (
        "no verified case yet"
        if metrics.median_lead_time_days is None
        else f"median {metrics.median_lead_time_days:.2f} days over {metrics.verified} cases"
    )
    rate = metrics.recurrence_rate
    recurrence = (
        "no verified case yet"
        if rate is None
        else f"{metrics.recurred} of {metrics.verified} fixed sources flagged again ({rate:.0%})"
    )
    oldest = (
        f", oldest flagged {metrics.oldest_unreviewed_at:%Y-%m-%d %H:%M}"
        if metrics.oldest_unreviewed_at
        else ""
    )
    return "\n".join(
        [
            f"failure types: {types}",
            f"case states: {states or 'no cases'}",
            f"review backlog: {metrics.review_backlog} flagged and not reviewed{oldest}",
            f"lead time, flagged to verified: {lead}",
            f"recurrence: {recurrence}",
        ]
    )
