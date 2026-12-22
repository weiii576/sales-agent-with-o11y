import uuid
from typing import Any, cast

from langsmith import Client
from sales_core.feedback.langsmith import LangSmithFeedbackSink, Tracing
from sales_core.feedback.signals import JudgedBy, ReviewFlag, Signal, SignalKey

RUN_ID = uuid.uuid4()
PROJECT_ID = uuid.uuid4()


class FeedbackCapturingClient:
    def __init__(self) -> None:
        self.created: list[dict[str, Any]] = []

    def create_feedback(self, **feedback: Any) -> None:
        self.created.append(feedback)


def _sink() -> tuple[LangSmithFeedbackSink, FeedbackCapturingClient]:
    client = FeedbackCapturingClient()
    tracing = Tracing(client=cast(Client, client), project_name="test", project_id=PROJECT_ID)
    return LangSmithFeedbackSink(tracing), client


def test_judge_score_carries_the_judge_model_and_prompt_version() -> None:
    sink, client = _sink()

    sink.write(
        RUN_ID,
        Signal(
            SignalKey.GROUNDEDNESS, 0, "回覆的 24 個月沒有依據。", JudgedBy("judge-a", "abc123")
        ),
    )

    [feedback] = client.created
    assert feedback["key"] == "groundedness"
    assert feedback["score"] == 0
    assert feedback["comment"] == "回覆的 24 個月沒有依據。"
    assert feedback["feedback_source_type"] == "model"
    assert feedback["source_info"] == {"judge_model": "judge-a", "judge_prompt_version": "abc123"}


def test_program_signal_has_no_judge_provenance() -> None:
    sink, client = _sink()

    sink.write(RUN_ID, Signal(SignalKey.ABSTAINED, 1))

    assert client.created[0]["feedback_source_type"] == "api"
    assert client.created[0]["source_info"] is None


def test_feedback_never_extends_trace_retention_and_names_the_project() -> None:
    sink, client = _sink()

    sink.write(RUN_ID, Signal(SignalKey.GROUNDEDNESS, 1, "有依據。", JudgedBy("judge-a", "abc123")))
    sink.flag(RUN_ID, ReviewFlag("answer_relevance = 0", "回覆講的是退貨。"))

    for feedback in client.created:
        assert feedback["extend_trace_retention"] is False
        assert feedback["session_id"] == PROJECT_ID
        assert feedback["trace_id"] == RUN_ID


def test_rewriting_a_score_for_the_same_run_reuses_the_feedback_row() -> None:
    sink, client = _sink()

    sink.write(RUN_ID, Signal(SignalKey.GROUNDEDNESS, 1, "有依據。", JudgedBy("judge-a", "abc123")))
    sink.write(RUN_ID, Signal(SignalKey.GROUNDEDNESS, 1, "有依據。", JudgedBy("judge-a", "abc123")))
    sink.write(
        RUN_ID, Signal(SignalKey.ANSWER_RELEVANCE, 1, "有回應。", JudgedBy("judge-a", "abc"))
    )
    sink.write(uuid.uuid4(), Signal(SignalKey.GROUNDEDNESS, 1, "有依據。", JudgedBy("j", "v")))

    ids = [feedback["feedback_id"] for feedback in client.created]
    assert ids[0] == ids[1]
    assert len(set(ids)) == 3


def test_review_flag_is_one_row_per_trigger_whatever_the_reason() -> None:
    sink, client = _sink()

    sink.flag(RUN_ID, ReviewFlag("context_sufficiency = 0", "段落沒有寫貨到付款。"))
    sink.flag(RUN_ID, ReviewFlag("context_sufficiency = 0", "找不到貨到付款的說明。"))
    sink.flag(RUN_ID, ReviewFlag("user_score = 0"))

    ids = [feedback["feedback_id"] for feedback in client.created]
    assert ids[0] == ids[1]
    assert ids[0] != ids[2]
    assert [feedback["key"] for feedback in client.created] == ["needs_review"] * 3
    assert client.created[0]["comment"] == "context_sufficiency = 0：段落沒有寫貨到付款。"
    assert client.created[2]["comment"] == "user_score = 0"


def test_contact_details_in_a_judge_reason_are_masked() -> None:
    sink, client = _sink()

    sink.write(
        RUN_ID,
        Signal(SignalKey.GROUNDEDNESS, 1, "回覆轉述了電話 0912-345-678。", JudgedBy("j", "v")),
    )

    assert "0912" not in client.created[0]["comment"]
