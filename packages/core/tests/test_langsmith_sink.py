import asyncio
import uuid
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from typing import Any, cast

import httpx
from langsmith import Client, NotFoundError
from sales_core.db.models import TriggerKind
from sales_core.feedback.langsmith import LangSmithFeedbackSink, LangSmithReviewQueue, Tracing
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
    sink.flag(
        RUN_ID, ReviewFlag(TriggerKind.IRRELEVANT, "answer_relevance = 0", "回覆講的是退貨。")
    )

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

    sink.flag(
        RUN_ID,
        ReviewFlag(
            TriggerKind.CONTEXT_INSUFFICIENT, "context_sufficiency = 0", "段落沒有寫貨到付款。"
        ),
    )
    sink.flag(
        RUN_ID,
        ReviewFlag(
            TriggerKind.CONTEXT_INSUFFICIENT, "context_sufficiency = 0", "找不到貨到付款的說明。"
        ),
    )
    sink.flag(RUN_ID, ReviewFlag(TriggerKind.THUMBS_DOWN, "user_score = 0"))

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


class QueueCapturingClient:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.loops: list[asyncio.AbstractEventLoop] = []
        self.queued: set[str] = set()
        self.annotation_queues = SimpleNamespace(
            items=SimpleNamespace(create=self._create, delete_all=self._delete_all)
        )

    async def _create(self, queue_id: str, **request: Any) -> None:
        self.loops.append(asyncio.get_running_loop())
        self.calls.append({"queue_id": queue_id, **request})
        self.queued.update(item["run_id"] for item in request["items"])

    async def _delete_all(self, queue_id: str, *, run_ids: list[str]) -> None:
        if not self.queued.issuperset(run_ids):
            raise NotFoundError(
                "annotation queue item not found",
                response=httpx.Response(
                    404, request=httpx.Request("POST", "https://langsmith.test")
                ),
                body=None,
            )
        self.queued.difference_update(run_ids)


def test_review_queue_adds_the_run_as_a_run_item_of_the_project() -> None:
    client = QueueCapturingClient()
    tracing = Tracing(client=cast(Client, client), project_name="test", project_id=PROJECT_ID)
    queue_id = uuid.uuid4()

    LangSmithReviewQueue(tracing, queue_id, extend_trace_retention=True).add(RUN_ID)

    assert client.calls == [
        {
            "queue_id": str(queue_id),
            "items": [{"item_type": "RUN", "run_id": str(RUN_ID), "session_id": str(PROJECT_ID)}],
            "extend_trace_retention": True,
        }
    ]


def test_review_queue_reuses_one_event_loop_for_every_add() -> None:
    client = QueueCapturingClient()
    tracing = Tracing(client=cast(Client, client), project_name="test", project_id=PROJECT_ID)
    queue = LangSmithReviewQueue(tracing, uuid.uuid4(), extend_trace_retention=False)

    queue.add(RUN_ID)
    queue.add(uuid.uuid4())

    assert len(client.loops) == 2
    assert client.loops[0] is client.loops[1]
    assert not client.loops[0].is_closed()


def test_review_queue_adds_from_many_threads_all_arrive_on_the_same_open_loop() -> None:
    client = QueueCapturingClient()
    tracing = Tracing(client=cast(Client, client), project_name="test", project_id=PROJECT_ID)
    queue = LangSmithReviewQueue(tracing, uuid.uuid4(), extend_trace_retention=False)
    run_ids = [uuid.uuid4() for _ in range(40)]

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(queue.add, run_ids))

    assert sorted(call["items"][0]["run_id"] for call in client.calls) == sorted(map(str, run_ids))
    assert len(set(client.loops)) == 1
    assert not client.loops[0].is_closed()


def test_review_queue_removes_a_reviewed_run_and_ignores_one_that_was_never_queued() -> None:
    client = QueueCapturingClient()
    tracing = Tracing(client=cast(Client, client), project_name="test", project_id=PROJECT_ID)
    queue = LangSmithReviewQueue(tracing, uuid.uuid4(), extend_trace_retention=False)
    queue.add(RUN_ID)

    queue.remove(RUN_ID)
    queue.remove(RUN_ID)
    queue.remove(uuid.uuid4())

    assert client.queued == set()
