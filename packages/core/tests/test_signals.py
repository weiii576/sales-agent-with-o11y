import uuid

from sales_core.feedback.signals import (
    Signal,
    SignalKey,
    escalated,
    rephrased,
    user_score,
    write_signals,
)
from sales_core.testing import RecordingFeedbackSink

RUN_ID = uuid.uuid4()


def _written(*signals: Signal) -> list[Signal]:
    sink = RecordingFeedbackSink()
    write_signals(sink, RUN_ID, signals)
    return sink.for_run(RUN_ID)


def test_thumbs_down_asks_for_review_and_keeps_the_comment() -> None:
    assert _written(user_score(0, "答非所問")) == [
        Signal(SignalKey.USER_SCORE, 0, "答非所問"),
        Signal(SignalKey.NEEDS_REVIEW, 1, "user_score = 0"),
    ]


def test_thumbs_up_does_not_ask_for_review() -> None:
    assert _written(user_score(1, None)) == [Signal(SignalKey.USER_SCORE, 1)]


def test_escalation_asks_for_review() -> None:
    assert _written(escalated()) == [
        Signal(SignalKey.ESCALATED, 1),
        Signal(SignalKey.NEEDS_REVIEW, 1, "escalated = 1"),
    ]


def test_rephrase_asks_for_review() -> None:
    assert _written(rephrased()) == [
        Signal(SignalKey.REPHRASED, 1),
        Signal(SignalKey.NEEDS_REVIEW, 1, "rephrased = 1"),
    ]


def test_abstention_asks_for_review_and_an_answered_turn_does_not() -> None:
    assert _written(Signal(SignalKey.ABSTAINED, 1)) == [
        Signal(SignalKey.ABSTAINED, 1),
        Signal(SignalKey.NEEDS_REVIEW, 1, "abstained = 1"),
    ]
    assert _written(Signal(SignalKey.ABSTAINED, 0)) == [Signal(SignalKey.ABSTAINED, 0)]


def test_retrieval_signals_never_ask_for_review() -> None:
    signals = (
        Signal(SignalKey.RETRIEVAL_EMPTY, 1),
        Signal(SignalKey.RETRIEVAL_TOP_SCORE, 0.0),
        Signal(SignalKey.RETRIEVAL_ROUNDS, 1),
    )

    assert _written(*signals) == list(signals)
