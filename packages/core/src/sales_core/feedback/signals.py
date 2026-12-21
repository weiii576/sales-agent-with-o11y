import enum
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal, Protocol

from sales_core.agent.outcome import TurnOutcome


class SignalKey(enum.StrEnum):
    RETRIEVAL_EMPTY = "retrieval_empty"
    RETRIEVAL_TOP_SCORE = "retrieval_top_score"
    RETRIEVAL_ROUNDS = "retrieval_rounds"
    ABSTAINED = "abstained"
    USER_SCORE = "user_score"
    REPHRASED = "rephrased"
    ESCALATED = "escalated"
    NEEDS_REVIEW = "needs_review"


@dataclass(frozen=True)
class Signal:
    key: SignalKey
    score: float
    comment: str | None = None


REVIEW_TRIGGERS: dict[SignalKey, float] = {
    SignalKey.USER_SCORE: 0,
    SignalKey.REPHRASED: 1,
    SignalKey.ESCALATED: 1,
    SignalKey.ABSTAINED: 1,
}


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


def review_request(signal: Signal) -> Signal | None:
    if REVIEW_TRIGGERS.get(signal.key) != signal.score:
        return None
    return Signal(SignalKey.NEEDS_REVIEW, 1, f"{signal.key} = {signal.score:g}")


class FeedbackSink(Protocol):
    def write(self, run_id: uuid.UUID, signal: Signal) -> None: ...


class DiscardingFeedbackSink:
    def write(self, run_id: uuid.UUID, signal: Signal) -> None:
        return None


def write_signals(sink: FeedbackSink, run_id: uuid.UUID, signals: Iterable[Signal]) -> None:
    for signal in signals:
        sink.write(run_id, signal)
        review = review_request(signal)
        if review is not None:
            sink.write(run_id, review)
