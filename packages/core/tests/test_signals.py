import uuid

from sales_core.feedback.signals import (
    JudgedBy,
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
        Signal(SignalKey.NEEDS_REVIEW, 1, "user_score = 0：答非所問"),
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


JUDGE = JudgedBy("judge-model", "v1")


def _verdicts(sufficiency: int, groundedness: int, relevance: int) -> list[Signal]:
    return [
        Signal(SignalKey.CONTEXT_SUFFICIENCY, sufficiency, "段落沒有寫貨到付款。", JUDGE),
        Signal(SignalKey.GROUNDEDNESS, groundedness, "回覆的 24 個月沒有依據。", JUDGE),
        Signal(SignalKey.ANSWER_RELEVANCE, relevance, "回覆講的是退貨。", JUDGE),
    ]


def _review_comments(*signals: Signal) -> list[str | None]:
    return [signal.comment for signal in _written(*signals) if signal.key is SignalKey.NEEDS_REVIEW]


def test_turn_that_passes_every_judge_is_not_sent_for_review() -> None:
    assert _review_comments(*_verdicts(1, 1, 1)) == []


def test_insufficient_context_asks_for_review_with_the_judge_reason() -> None:
    assert _review_comments(*_verdicts(0, 1, 1)) == [
        "context_sufficiency = 0：段落沒有寫貨到付款。"
    ]


def test_ungrounded_answer_on_sufficient_context_asks_for_review() -> None:
    assert _review_comments(*_verdicts(1, 0, 1)) == [
        "context_sufficiency = 1 and groundedness = 0：回覆的 24 個月沒有依據。"
    ]


def test_ungrounded_answer_on_insufficient_context_is_reported_once_as_insufficient() -> None:
    assert _review_comments(*_verdicts(0, 0, 1)) == [
        "context_sufficiency = 0：段落沒有寫貨到付款。"
    ]


def test_irrelevant_answer_asks_for_review() -> None:
    assert _review_comments(*_verdicts(1, 1, 0)) == ["answer_relevance = 0：回覆講的是退貨。"]


def test_two_failed_conditions_ask_for_review_once_each() -> None:
    assert _review_comments(*_verdicts(1, 0, 0)) == [
        "context_sufficiency = 1 and groundedness = 0：回覆的 24 個月沒有依據。",
        "answer_relevance = 0：回覆講的是退貨。",
    ]


def test_groundedness_alone_does_not_ask_for_review() -> None:
    assert _review_comments(Signal(SignalKey.GROUNDEDNESS, 0, "沒有依據。", JUDGE)) == []
