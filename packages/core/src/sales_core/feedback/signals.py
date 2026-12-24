import enum
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal, Protocol

from sales_core.agent.outcome import TurnOutcome
from sales_core.db.models import TriggerKind


class SignalKey(enum.StrEnum):
    RETRIEVAL_EMPTY = "retrieval_empty"
    RETRIEVAL_TOP_SCORE = "retrieval_top_score"
    RETRIEVAL_ROUNDS = "retrieval_rounds"
    ABSTAINED = "abstained"
    USER_SCORE = "user_score"
    REPHRASED = "rephrased"
    ESCALATED = "escalated"
    CONTEXT_SUFFICIENCY = "context_sufficiency"
    GROUNDEDNESS = "groundedness"
    ANSWER_RELEVANCE = "answer_relevance"
    NEEDS_REVIEW = "needs_review"


@dataclass(frozen=True)
class JudgedBy:
    model: str
    prompt_version: str


@dataclass(frozen=True)
class Signal:
    key: SignalKey
    score: float
    comment: str | None = None
    judged_by: JudgedBy | None = None


@dataclass(frozen=True)
class ReviewTrigger:
    kind: TriggerKind
    conditions: tuple[tuple[SignalKey, float], ...]
    explained_by: SignalKey | None = None

    @property
    def label(self) -> str:
        return " and ".join(f"{key} = {score:g}" for key, score in self.conditions)


REVIEW_TRIGGERS: tuple[ReviewTrigger, ...] = (
    ReviewTrigger(
        TriggerKind.THUMBS_DOWN, ((SignalKey.USER_SCORE, 0),), explained_by=SignalKey.USER_SCORE
    ),
    ReviewTrigger(TriggerKind.REPHRASED, ((SignalKey.REPHRASED, 1),)),
    ReviewTrigger(TriggerKind.ESCALATED, ((SignalKey.ESCALATED, 1),)),
    ReviewTrigger(TriggerKind.ABSTAINED, ((SignalKey.ABSTAINED, 1),)),
    ReviewTrigger(
        TriggerKind.CONTEXT_INSUFFICIENT,
        ((SignalKey.CONTEXT_SUFFICIENCY, 0),),
        explained_by=SignalKey.CONTEXT_SUFFICIENCY,
    ),
    ReviewTrigger(
        TriggerKind.UNGROUNDED,
        ((SignalKey.CONTEXT_SUFFICIENCY, 1), (SignalKey.GROUNDEDNESS, 0)),
        explained_by=SignalKey.GROUNDEDNESS,
    ),
    ReviewTrigger(
        TriggerKind.IRRELEVANT,
        ((SignalKey.ANSWER_RELEVANCE, 0),),
        explained_by=SignalKey.ANSWER_RELEVANCE,
    ),
)


@dataclass(frozen=True)
class ReviewFlag:
    kind: TriggerKind
    trigger: str
    reason: str | None = None

    def as_signal(self) -> Signal:
        comment = self.trigger if self.reason is None else f"{self.trigger}：{self.reason}"
        return Signal(SignalKey.NEEDS_REVIEW, 1, comment)


def turn_signals(outcome: TurnOutcome) -> tuple[Signal, ...]:
    abstained = Signal(SignalKey.ABSTAINED, int(outcome.abstained))
    if not outcome.searches:
        return (abstained,)
    scores = [passage.score for record in outcome.searches for passage in record.passages]
    return (
        Signal(SignalKey.RETRIEVAL_EMPTY, int(not scores)),
        Signal(SignalKey.RETRIEVAL_TOP_SCORE, max(scores, default=0.0)),
        Signal(SignalKey.RETRIEVAL_ROUNDS, len(outcome.searches)),
        abstained,
    )


def user_score(score: Literal[0, 1], comment: str | None) -> Signal:
    return Signal(SignalKey.USER_SCORE, score, comment)


def escalated() -> Signal:
    return Signal(SignalKey.ESCALATED, 1)


def rephrased() -> Signal:
    return Signal(SignalKey.REPHRASED, 1)


def review_flags(signals: Iterable[Signal]) -> tuple[ReviewFlag, ...]:
    by_key = {signal.key: signal for signal in signals}
    return tuple(
        ReviewFlag(
            trigger.kind,
            trigger.label,
            by_key[trigger.explained_by].comment if trigger.explained_by is not None else None,
        )
        for trigger in REVIEW_TRIGGERS
        if all(key in by_key and by_key[key].score == score for key, score in trigger.conditions)
    )


class FeedbackSink(Protocol):
    def write(self, run_id: uuid.UUID, signal: Signal) -> None: ...

    def flag(self, run_id: uuid.UUID, flag: ReviewFlag) -> None: ...


class DiscardingFeedbackSink:
    def write(self, run_id: uuid.UUID, signal: Signal) -> None:
        return None

    def flag(self, run_id: uuid.UUID, flag: ReviewFlag) -> None:
        return None


def write_signals(
    sink: FeedbackSink, run_id: uuid.UUID, signals: Iterable[Signal]
) -> tuple[ReviewFlag, ...]:
    written = tuple(signals)
    for signal in written:
        sink.write(run_id, signal)
    flags = review_flags(written)
    for flag in flags:
        sink.flag(run_id, flag)
    return flags
