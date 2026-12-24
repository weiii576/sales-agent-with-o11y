import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Protocol

from pydantic import BaseModel, ConfigDict
from sales_core.db.models import FailureType
from sales_core.feedback.langsmith import Tracing
from sales_core.feedback.review_setup import (
    CORRECTION,
    EXPECTED_DOC,
    FAILURE_TYPE,
    FAILURE_TYPES,
    IS_WRONG,
)
from sales_core.feedback.signals import SignalKey
from sales_core.fixes.reviews import SIMULATED_REVIEW_MARKER

from sales_sim.reactions import Verdict
from sales_sim.run import ConversationResult, Purpose
from sales_sim.scenarios import Catalogue, Expectation, PlantedContentError, PlantedGap

WRONG_LABEL = "是"
NOT_WRONG_LABEL = "否"
_FAILURE_TYPE_NUMBER = {
    FailureType(letter): number for number, letter in enumerate(FAILURE_TYPES, start=1)
}


@dataclass(frozen=True)
class Wrong:
    failure_type: FailureType
    correction: str
    expected_doc: str | None


@dataclass(frozen=True)
class NotWrong:
    pass


@dataclass(frozen=True)
class NoReview:
    reason: str


type Decision = Wrong | NotWrong | NoReview


def decide(expectation: Expectation, verdict: Verdict, cited_doc_ids: Sequence[str]) -> Decision:
    match expectation, verdict:
        case (PlantedContentError() | PlantedGap(), Verdict.MATCHES_TRUTH):
            return NotWrong()
        case (PlantedContentError(doc_id=doc_id, truth=truth), Verdict.DIFFERS_FROM_TRUTH):
            if doc_id not in cited_doc_ids:
                return NoReview(
                    f"the answer differs from the truth but does not cite {doc_id}, "
                    "so the planted content error does not explain it"
                )
            return Wrong(FailureType.CONTENT_ERROR, truth, doc_id)
        case (PlantedGap(truth=truth), Verdict.ABSTAINED | Verdict.DIFFERS_FROM_TRUTH):
            return Wrong(FailureType.KNOWLEDGE_GAP, truth, None)
        case (PlantedContentError(), Verdict.ABSTAINED):
            return NoReview(
                "the agent abstained although the document holds an answer, "
                "which the planted content error does not explain"
            )
        case (PlantedContentError() | PlantedGap(), _):
            return NoReview(f"the answer was not compared with the truth ({verdict.value})")
        case _:
            return NoReview("the scenario has no known truth")


@dataclass(frozen=True)
class ReviewRow:
    run_id: uuid.UUID
    key: str
    score: float | None
    value: str
    comment: str


def marker_comment(planted_id: str, simulator_run: str) -> str:
    return (
        f"{SIMULATED_REVIEW_MARKER}：這筆審核結果由模擬器寫入，不是人工審核。"
        f"依據是埋錯清單 {planted_id} 的標準答案。模擬器執行編號 {simulator_run}。"
    )


def review_rows(run_id: uuid.UUID, decision: Wrong | NotWrong, comment: str) -> list[ReviewRow]:
    if isinstance(decision, NotWrong):
        return [ReviewRow(run_id, IS_WRONG, 0, NOT_WRONG_LABEL, comment)]
    rows = [
        ReviewRow(run_id, IS_WRONG, 1, WRONG_LABEL, comment),
        ReviewRow(
            run_id,
            FAILURE_TYPE,
            _FAILURE_TYPE_NUMBER[decision.failure_type],
            decision.failure_type.value,
            comment,
        ),
        ReviewRow(run_id, CORRECTION, None, decision.correction, comment),
    ]
    if decision.expected_doc is not None:
        rows.append(ReviewRow(run_id, EXPECTED_DOC, None, decision.expected_doc, comment))
    return rows


class ReviewBoard(Protocol):
    def flagged(self, run_ids: Sequence[uuid.UUID]) -> frozenset[uuid.UUID]: ...

    def write(self, row: ReviewRow) -> None: ...


class WrittenReview(BaseModel):
    model_config = ConfigDict(frozen=True)

    run_id: uuid.UUID
    scenario_id: str
    is_wrong: bool
    failure_type: FailureType | None
    expected_doc: str | None


class SkippedReview(BaseModel):
    model_config = ConfigDict(frozen=True)

    run_id: uuid.UUID
    scenario_id: str
    reason: str


class ReviewReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    available: bool
    runs_created: int = 0
    runs_flagged: int = 0
    written: tuple[WrittenReview, ...] = ()
    skipped: tuple[SkippedReview, ...] = ()


def simulate_review(
    board: ReviewBoard,
    catalogue: Catalogue,
    conversations: Iterable[ConversationResult],
    simulator_run: str,
) -> ReviewReport:
    asked = [
        (conversation, turn, turn.run_id)
        for conversation in conversations
        for turn in conversation.turns
        if turn.run_id is not None
    ]
    flagged = board.flagged([run_id for _, _, run_id in asked])
    written: list[WrittenReview] = []
    skipped: list[SkippedReview] = []
    reviewed_conversations: set[str] = set()
    for conversation, turn, run_id in asked:
        if run_id not in flagged:
            continue
        expectation = catalogue.by_id(conversation.scenario_id).expectation
        decision: Decision
        if turn.purpose not in (Purpose.QUESTION, Purpose.REPHRASE):
            decision = NoReview(f"a {turn.purpose.value} turn does not ask the scenario's question")
        elif conversation.client_id in reviewed_conversations:
            decision = NoReview(
                "an earlier turn of this conversation already carries the review of this scenario"
            )
        else:
            decision = decide(expectation, turn.verdict, turn.cited_doc_ids)
        if isinstance(decision, NoReview):
            skipped.append(
                SkippedReview(
                    run_id=run_id, scenario_id=conversation.scenario_id, reason=decision.reason
                )
            )
            continue
        assert isinstance(expectation, PlantedContentError | PlantedGap), (
            "only a scenario with a known truth is reviewed"
        )
        for row in review_rows(
            run_id, decision, marker_comment(expectation.planted_id, simulator_run)
        ):
            board.write(row)
        reviewed_conversations.add(conversation.client_id)
        wrong = decision if isinstance(decision, Wrong) else None
        written.append(
            WrittenReview(
                run_id=run_id,
                scenario_id=conversation.scenario_id,
                is_wrong=wrong is not None,
                failure_type=wrong.failure_type if wrong else None,
                expected_doc=wrong.expected_doc if wrong else None,
            )
        )
    return ReviewReport(
        available=True,
        runs_created=len(asked),
        runs_flagged=len(flagged),
        written=tuple(written),
        skipped=tuple(skipped),
    )


class LangSmithReviewBoard:
    def __init__(self, tracing: Tracing) -> None:
        self._tracing = tracing

    def flagged(self, run_ids: Sequence[uuid.UUID]) -> frozenset[uuid.UUID]:
        if not run_ids:
            return frozenset()
        asked = set(run_ids)
        return frozenset(
            run_id
            for feedback in self._tracing.client.list_feedback(
                run_ids=list(run_ids), feedback_key=[SignalKey.NEEDS_REVIEW]
            )
            if feedback.run_id is not None
            and feedback.session_id == self._tracing.project_id
            and (run_id := uuid.UUID(str(feedback.run_id))) in asked
        )

    def write(self, row: ReviewRow) -> None:
        self._tracing.client.create_feedback(
            key=row.key,
            score=row.score,
            value=row.value,
            comment=row.comment,
            trace_id=row.run_id,
            session_id=self._tracing.project_id,
            feedback_id=uuid.uuid5(row.run_id, f"simulated-review:{row.key}"),
            feedback_source_type="api",
            extend_trace_retention=False,
        )
