import uuid
from dataclasses import dataclass, field

import pytest
from sales_core.agent.outcome import ToolOutput
from sales_core.db.models import JudgeVerdict, ReviewRequest
from sales_core.detection.pipeline import Detection, sampled
from sales_core.detection.store import DetectionStore
from sales_core.detection.task import JudgeTask
from sales_core.feedback.signals import (
    DiscardingFeedbackSink,
    FeedbackSink,
    JudgedBy,
    Signal,
    SignalKey,
)
from sales_core.judging.judges import JUDGES, JudgedTurn, JudgeOutputError
from sales_core.testing import (
    PASS,
    RecordingFeedbackSink,
    RecordingReviewQueue,
    ScriptedJudgeModel,
    fail,
)
from sqlalchemy import Engine, select

VERSIONS = {judge.key: judge.prompt_version for judge in JUDGES}
JUDGE_KEYS = [judge.key for judge in JUDGES]


def _task(*, flagged: bool = False) -> JudgeTask:
    return JudgeTask(
        run_id=uuid.uuid4(),
        turn=JudgedTurn(
            question="可以貨到付款嗎？",
            tool_outputs=(
                ToolOutput(
                    tool="search_knowledge",
                    arguments='{"query": "是否提供貨到付款"}',
                    content="[K1]\n付款方式：信用卡、ATM 轉帳、行動支付。",
                ),
            ),
            answer="目前沒有貨到付款的資訊，需要轉接真人客服嗎？",
        ),
        flagged=flagged,
    )


@dataclass
class Bench:
    engine: Engine
    sink: RecordingFeedbackSink = field(default_factory=RecordingFeedbackSink)
    queue: RecordingReviewQueue = field(default_factory=RecordingReviewQueue)

    def detection(
        self,
        model: ScriptedJudgeModel,
        *,
        sample_rate: float = 1.0,
        feedback: FeedbackSink | None = None,
        queued: bool = True,
    ) -> Detection:
        return Detection(
            store=DetectionStore(self.engine),
            judge_model=model,
            feedback=feedback or self.sink,
            review_queue=self.queue if queued else None,
            sample_rate=sample_rate,
        )

    def scores(self, run_id: uuid.UUID) -> dict[SignalKey, float]:
        return {
            signal.key: signal.score
            for signal in self.sink.for_run(run_id)
            if signal.key in JUDGE_KEYS
        }

    def review_comments(self, run_id: uuid.UUID) -> set[str | None]:
        return {
            signal.comment
            for signal in self.sink.for_run(run_id)
            if signal.key is SignalKey.NEEDS_REVIEW
        }


@pytest.fixture
def bench(clean_database: Engine) -> Bench:
    return Bench(engine=clean_database)


def test_clean_turn_gets_three_passing_scores_and_is_not_queued(bench: Bench) -> None:
    task = _task()

    bench.detection(ScriptedJudgeModel()).judge_turn(task)

    assert bench.sink.for_run(task.run_id) == [
        Signal(key, 1, "符合條件。", JudgedBy("scripted-judge", VERSIONS[key]))
        for key in JUDGE_KEYS
    ]
    assert bench.queue.added == []


def test_insufficient_context_is_flagged_and_queued(bench: Bench) -> None:
    task = _task()
    model = ScriptedJudgeModel(context_sufficiency=fail("段落沒有寫貨到付款。"))

    bench.detection(model).judge_turn(task)

    assert bench.scores(task.run_id) == {
        SignalKey.CONTEXT_SUFFICIENCY: 0,
        SignalKey.GROUNDEDNESS: 1,
        SignalKey.ANSWER_RELEVANCE: 1,
    }
    assert bench.review_comments(task.run_id) == {"context_sufficiency = 0：段落沒有寫貨到付款。"}
    assert bench.queue.added == [task.run_id]


def test_ungrounded_answer_on_sufficient_context_is_flagged_and_queued(bench: Bench) -> None:
    task = _task()

    bench.detection(ScriptedJudgeModel(groundedness=fail("24 個月沒有依據。"))).judge_turn(task)

    assert bench.review_comments(task.run_id) == {
        "context_sufficiency = 1 and groundedness = 0：24 個月沒有依據。"
    }
    assert bench.queue.added == [task.run_id]


def test_irrelevant_answer_is_flagged_and_queued(bench: Bench) -> None:
    task = _task()

    bench.detection(ScriptedJudgeModel(answer_relevance=fail("回覆講的是退貨。"))).judge_turn(task)

    assert bench.review_comments(task.run_id) == {"answer_relevance = 0：回覆講的是退貨。"}
    assert bench.queue.added == [task.run_id]


def test_run_flagged_for_two_reasons_is_queued_once(bench: Bench) -> None:
    task = _task()
    model = ScriptedJudgeModel(
        groundedness=fail("24 個月沒有依據。"), answer_relevance=fail("回覆講的是退貨。")
    )

    bench.detection(model).judge_turn(task)

    assert len(bench.review_comments(task.run_id)) == 2
    assert bench.queue.added == [task.run_id]


def test_thumbs_down_on_a_clean_judged_run_queues_it_once(bench: Bench) -> None:
    task = _task()
    detection = bench.detection(ScriptedJudgeModel())
    detection.judge_turn(task)

    detection.request_review(task.run_id)
    detection.request_review(task.run_id)

    assert bench.queue.added == [task.run_id]


def test_run_flagged_by_a_judge_and_then_by_the_user_is_queued_once(bench: Bench) -> None:
    task = _task()
    detection = bench.detection(ScriptedJudgeModel(answer_relevance=fail("回覆講的是退貨。")))

    detection.judge_turn(task)
    detection.request_review(task.run_id)

    assert bench.queue.added == [task.run_id]


def test_run_flagged_by_the_user_before_it_is_judged_is_queued_once(bench: Bench) -> None:
    task = _task()
    detection = bench.detection(ScriptedJudgeModel(answer_relevance=fail("回覆講的是退貨。")))

    detection.request_review(task.run_id)
    detection.judge_turn(task)

    assert bench.queue.added == [task.run_id]


def test_malformed_judge_output_fails_the_job_and_writes_no_score(bench: Bench) -> None:
    task = _task()

    with pytest.raises(JudgeOutputError):
        bench.detection(ScriptedJudgeModel(answer_relevance="我覺得還可以")).judge_turn(task)

    assert bench.sink.for_run(task.run_id) == []
    assert bench.queue.added == []


def test_retry_after_malformed_output_asks_only_the_judge_that_failed(bench: Bench) -> None:
    task = _task()
    model = ScriptedJudgeModel(
        context_sufficiency=fail("段落沒有寫貨到付款。"), answer_relevance=["我覺得還可以", PASS]
    )
    detection = bench.detection(model)
    with pytest.raises(JudgeOutputError):
        detection.judge_turn(task)

    detection.judge_turn(task)

    assert model.calls == [*JUDGE_KEYS, SignalKey.ANSWER_RELEVANCE]
    assert bench.scores(task.run_id) == {
        SignalKey.CONTEXT_SUFFICIENCY: 0,
        SignalKey.GROUNDEDNESS: 1,
        SignalKey.ANSWER_RELEVANCE: 1,
    }
    assert bench.queue.added == [task.run_id]


def test_retry_after_the_queue_was_unreachable_keeps_the_first_verdicts(bench: Bench) -> None:
    task = _task()
    model = ScriptedJudgeModel(
        context_sufficiency=[fail("段落沒有寫貨到付款。"), PASS],
    )
    bench.queue.failures_before_success = 1
    detection = bench.detection(model)
    with pytest.raises(ConnectionError):
        detection.judge_turn(task)

    detection.judge_turn(task)
    detection.judge_turn(task)

    assert model.calls == JUDGE_KEYS
    assert bench.review_comments(task.run_id) == {"context_sufficiency = 0：段落沒有寫貨到付款。"}
    assert set(bench.sink.for_run(task.run_id)) == {
        Signal(
            SignalKey.CONTEXT_SUFFICIENCY,
            0,
            "段落沒有寫貨到付款。",
            JudgedBy("scripted-judge", VERSIONS[SignalKey.CONTEXT_SUFFICIENCY]),
        ),
        Signal(
            SignalKey.GROUNDEDNESS,
            1,
            "符合條件。",
            JudgedBy("scripted-judge", VERSIONS[SignalKey.GROUNDEDNESS]),
        ),
        Signal(
            SignalKey.ANSWER_RELEVANCE,
            1,
            "符合條件。",
            JudgedBy("scripted-judge", VERSIONS[SignalKey.ANSWER_RELEVANCE]),
        ),
        Signal(SignalKey.NEEDS_REVIEW, 1, "context_sufficiency = 0：段落沒有寫貨到付款。"),
    }
    assert bench.queue.added == [task.run_id]


def test_unsampled_turn_is_not_judged(bench: Bench) -> None:
    task = _task()
    model = ScriptedJudgeModel()

    bench.detection(model, sample_rate=0).judge_turn(task)

    assert model.calls == []
    assert bench.sink.for_run(task.run_id) == []
    assert bench.queue.added == []


def test_turn_flagged_by_a_program_signal_is_judged_whatever_the_rate(bench: Bench) -> None:
    task = _task(flagged=True)

    bench.detection(ScriptedJudgeModel(), sample_rate=0).judge_turn(task)

    assert set(bench.scores(task.run_id)) == set(JUDGE_KEYS)


def test_unsampled_turn_is_judged_when_the_user_flags_it_later(bench: Bench) -> None:
    task = _task()
    model = ScriptedJudgeModel()
    detection = bench.detection(model, sample_rate=0)
    detection.judge_turn(task)

    detection.request_review(task.run_id)
    detection.request_review(task.run_id)

    assert model.calls == JUDGE_KEYS
    assert set(bench.scores(task.run_id)) == set(JUDGE_KEYS)
    assert bench.queue.added == [task.run_id]


def test_turn_the_user_flagged_before_its_judge_task_ran_is_judged(bench: Bench) -> None:
    task = _task()
    detection = bench.detection(ScriptedJudgeModel(), sample_rate=0)
    detection.request_review(task.run_id)

    detection.judge_turn(task)

    assert set(bench.scores(task.run_id)) == set(JUDGE_KEYS)
    assert bench.queue.added == [task.run_id]


def test_turn_whose_judges_kept_failing_is_judged_when_the_user_flags_it(bench: Bench) -> None:
    task = _task()
    with pytest.raises(JudgeOutputError):
        bench.detection(ScriptedJudgeModel(groundedness="我覺得還可以")).judge_turn(task)

    bench.detection(ScriptedJudgeModel()).request_review(task.run_id)

    assert set(bench.scores(task.run_id)) == set(JUDGE_KEYS)
    assert bench.queue.added == [task.run_id]


def test_turn_flagged_by_a_program_signal_is_queued_even_when_every_judge_passes(
    bench: Bench,
) -> None:
    task = _task(flagged=True)

    bench.detection(ScriptedJudgeModel()).judge_turn(task)

    assert bench.review_comments(task.run_id) == set()
    assert bench.queue.added == [task.run_id]


def test_flagged_turn_is_queued_even_when_its_judges_fail(bench: Bench) -> None:
    task = _task(flagged=True)

    with pytest.raises(JudgeOutputError):
        bench.detection(ScriptedJudgeModel(groundedness="我覺得還可以")).judge_turn(task)

    assert bench.queue.added == [task.run_id]


def test_sampling_keeps_about_the_configured_share_and_is_stable_per_run() -> None:
    run_ids = [uuid.UUID(int=number) for number in range(2000)]

    kept = [run_id for run_id in run_ids if sampled(run_id, 0.25)]

    assert 400 < len(kept) < 600
    assert kept == [run_id for run_id in run_ids if sampled(run_id, 0.25)]
    assert all(sampled(run_id, 1.0) for run_id in run_ids)
    assert not any(sampled(run_id, 0.0) for run_id in run_ids)


def test_without_langsmith_verdicts_are_kept_locally_and_nothing_is_queued(bench: Bench) -> None:
    task = _task()
    model = ScriptedJudgeModel(context_sufficiency=fail("段落沒有寫貨到付款。"))
    detection = bench.detection(model, feedback=DiscardingFeedbackSink(), queued=False)

    detection.judge_turn(task)
    detection.request_review(task.run_id)

    with bench.engine.connect() as connection:
        verdicts = connection.execute(
            select(
                JudgeVerdict.judge,
                JudgeVerdict.passed,
                JudgeVerdict.reason,
                JudgeVerdict.judge_model,
                JudgeVerdict.prompt_version,
            )
            .where(JudgeVerdict.run_id == task.run_id)
            .order_by(JudgeVerdict.judge)
        ).all()
        request = connection.execute(
            select(ReviewRequest.queued_at).where(ReviewRequest.run_id == task.run_id)
        ).one()
    assert [tuple(row) for row in verdicts] == [
        (
            "answer_relevance",
            True,
            "符合條件。",
            "scripted-judge",
            VERSIONS[SignalKey.ANSWER_RELEVANCE],
        ),
        (
            "context_sufficiency",
            False,
            "段落沒有寫貨到付款。",
            "scripted-judge",
            VERSIONS[SignalKey.CONTEXT_SUFFICIENCY],
        ),
        ("groundedness", True, "符合條件。", "scripted-judge", VERSIONS[SignalKey.GROUNDEDNESS]),
    ]
    assert request.queued_at is None
    assert bench.queue.added == []
