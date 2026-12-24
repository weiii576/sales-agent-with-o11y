import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Engine, func, select

from sales_core.agent.text import mask_contact_details
from sales_core.db.models import (
    CaseState,
    JudgeVerdict,
    ReviewCaseRow,
    ReviewRequest,
    ReviewRow,
    ReviewTriggerRow,
    TriggerKind,
    Turn,
)
from sales_core.feedback.signals import SignalKey
from sales_core.feedback.turns import EARLIER_MESSAGES_KEPT, TurnEvidence, TurnRecord
from sales_core.fixes.review_log import ReviewLog
from sales_core.fixes.reviews import RecordedReview
from sales_core.judging.judges import JUDGES

SPOT_CHECK_POOL = 50
NOT_REVIEWED = ReviewRequest.reviewed_at.is_(None)
OLDEST_FIRST = (ReviewRequest.requested_at, ReviewRequest.run_id)


@dataclass(frozen=True)
class Trigger:
    kind: TriggerKind
    reason: str | None


@dataclass(frozen=True)
class JudgeOpinion:
    judge: SignalKey
    passed: bool
    reason: str
    judge_model: str


@dataclass(frozen=True)
class PendingReview:
    run_id: uuid.UUID
    flagged_at: datetime
    message: str | None
    answer: str | None
    triggers: tuple[Trigger, ...]


@dataclass(frozen=True)
class TurnUnderReview:
    run_id: uuid.UUID
    asked_at: datetime
    flagged_at: datetime | None
    waits_for_review: bool
    message: str
    earlier_messages: tuple[str, ...]
    record: TurnRecord | None
    evidence: TurnEvidence | None
    opinions: tuple[JudgeOpinion, ...]
    triggers: tuple[Trigger, ...]
    reviews: tuple[RecordedReview, ...]
    case_state: CaseState | None


_JUDGE_ORDER = {judge.key: position for position, judge in enumerate(JUDGES)}
_TRIGGER_ORDER = {kind: position for position, kind in enumerate(TriggerKind)}


class ReviewQueueReader:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def _triggers(self, run_ids: list[uuid.UUID]) -> dict[uuid.UUID, tuple[Trigger, ...]]:
        with self._engine.connect() as connection:
            rows = connection.execute(
                select(ReviewTriggerRow).where(ReviewTriggerRow.run_id.in_(run_ids))
            ).all()
        found: dict[uuid.UUID, list[Trigger]] = {run_id: [] for run_id in run_ids}
        for row in sorted(rows, key=lambda row: _TRIGGER_ORDER[row.kind]):
            found[row.run_id].append(Trigger(row.kind, row.reason))
        return {run_id: tuple(triggers) for run_id, triggers in found.items()}

    def pending(self) -> list[PendingReview]:
        with self._engine.connect() as connection:
            rows = connection.execute(
                select(ReviewRequest.run_id, ReviewRequest.requested_at, Turn.message, Turn.outcome)
                .outerjoin(Turn, Turn.run_id == ReviewRequest.run_id)
                .where(NOT_REVIEWED)
                .order_by(*OLDEST_FIRST)
            ).all()
        triggers = self._triggers([row.run_id for row in rows])
        return [
            PendingReview(
                run_id=row.run_id,
                flagged_at=row.requested_at,
                message=None if row.message is None else mask_contact_details(row.message),
                answer=None if row.outcome is None else row.outcome["answer"],
                triggers=triggers[row.run_id],
            )
            for row in rows
        ]

    def next_pending(self) -> uuid.UUID | None:
        with self._engine.connect() as connection:
            return connection.execute(
                select(ReviewRequest.run_id).where(NOT_REVIEWED).order_by(*OLDEST_FIRST).limit(1)
            ).scalar_one_or_none()

    def spot_check_candidate(self) -> uuid.UUID | None:
        recent = (
            select(Turn.run_id)
            .where(
                Turn.outcome.is_not(None),
                Turn.run_id.not_in(select(ReviewRequest.run_id)),
                Turn.run_id.not_in(select(ReviewRow.run_id)),
            )
            .order_by(Turn.created_at.desc())
            .limit(SPOT_CHECK_POOL)
            .subquery()
        )
        with self._engine.connect() as connection:
            return connection.execute(
                select(recent.c.run_id).order_by(func.random()).limit(1)
            ).scalar_one_or_none()

    def turn(self, run_id: uuid.UUID) -> TurnUnderReview | None:
        with self._engine.connect() as connection:
            turn = connection.execute(select(Turn).where(Turn.run_id == run_id)).first()
            if turn is None:
                return None
            earlier = connection.execute(
                select(Turn.message)
                .where(Turn.thread_id == turn.thread_id, Turn.created_at < turn.created_at)
                .order_by(Turn.created_at.desc())
                .limit(EARLIER_MESSAGES_KEPT)
            ).scalars()
            earlier_messages = tuple(
                mask_contact_details(message) for message in reversed(list(earlier))
            )
            request = connection.execute(
                select(ReviewRequest.requested_at, ReviewRequest.reviewed_at).where(
                    ReviewRequest.run_id == run_id
                )
            ).first()
            verdicts = connection.execute(
                select(JudgeVerdict).where(JudgeVerdict.run_id == run_id)
            ).all()
            case_state = connection.execute(
                select(ReviewCaseRow.state).where(ReviewCaseRow.run_id == run_id)
            ).scalar_one_or_none()
        return TurnUnderReview(
            run_id=run_id,
            asked_at=turn.created_at,
            flagged_at=None if request is None else request.requested_at,
            waits_for_review=request is not None and request.reviewed_at is None,
            message=mask_contact_details(turn.message),
            earlier_messages=earlier_messages,
            record=None if turn.outcome is None else TurnRecord.model_validate(turn.outcome),
            evidence=None if turn.evidence is None else TurnEvidence.model_validate(turn.evidence),
            opinions=tuple(
                JudgeOpinion(SignalKey(row.judge), row.passed, row.reason, row.judge_model)
                for row in sorted(verdicts, key=lambda row: _JUDGE_ORDER[SignalKey(row.judge)])
            ),
            triggers=self._triggers([run_id])[run_id],
            reviews=tuple(ReviewLog(self._engine).history(run_id)),
            case_state=case_state,
        )
