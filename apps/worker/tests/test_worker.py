import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path

import procrastinate
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from sales_api.main import create_app
from sales_api.services import Services
from sales_core.agent.outcome import ToolOutput
from sales_core.agent.runner import Agent
from sales_core.agent.tools import AgentTools
from sales_core.detection.jobs import QueuedDetectionJobs, make_job_app
from sales_core.detection.pipeline import Detection
from sales_core.detection.store import DetectionStore
from sales_core.detection.task import JudgeTask
from sales_core.feedback.signals import SignalKey
from sales_core.feedback.turns import TurnLog
from sales_core.fixes.answers import AnswerIndex
from sales_core.fixes.loop import LoopReport
from sales_core.judging.judges import JUDGES, JudgedTurn
from sales_core.retrieval.search import Retriever
from sales_core.settings import Settings
from sales_core.testing import (
    PASS,
    RecordingFeedbackSink,
    RecordingReviewQueue,
    ScoresByContent,
    ScriptedChatModel,
    ScriptedJudgeModel,
    VectorsByText,
    direction,
    fail,
)
from sales_worker.main import ADVANCE_REVIEW_CASES, register_tasks, retry_jobs_of_dead_workers
from sqlalchemy import Engine, text

JUDGE_KEYS = [judge.key for judge in JUDGES]


@dataclass
class Rig:
    engine: Engine
    settings: Settings
    jobs: QueuedDetectionJobs
    sink: RecordingFeedbackSink = field(default_factory=RecordingFeedbackSink)
    queue: RecordingReviewQueue = field(default_factory=RecordingReviewQueue)

    def work(self, model: ScriptedJudgeModel, *, sample_rate: float = 1.0) -> None:
        asyncio.run(self._drain(self._worker_app(model, sample_rate)))

    def recover_and_work(self, model: ScriptedJudgeModel) -> None:
        asyncio.run(self._drain(self._worker_app(model, 1.0), recover=True))

    def judge_scores(self, run_id: uuid.UUID) -> dict[SignalKey, float]:
        return {
            signal.key: signal.score
            for signal in self.sink.for_run(run_id)
            if signal.key in JUDGE_KEYS
        }

    def job_states(self) -> list[tuple[str, str, int]]:
        with self.engine.connect() as connection:
            rows = connection.execute(
                text(
                    "select task_name, status::text, attempts "
                    "from procrastinate.procrastinate_jobs "
                    "where task_name not in ('retry_stalled_jobs', 'advance_review_cases') "
                    "order by id"
                )
            ).all()
        return [tuple(row) for row in rows]

    def update_jobs(self, assignment: str) -> None:
        with self.engine.begin() as connection:
            connection.execute(text("set local search_path to procrastinate"))
            connection.execute(text(f"update procrastinate_jobs set {assignment}"))

    def _worker_app(self, model: ScriptedJudgeModel, sample_rate: float) -> procrastinate.App:
        app = make_job_app(self.settings)
        detection = Detection(
            store=DetectionStore(self.engine),
            judge_model=model,
            feedback=self.sink,
            review_queue=self.queue,
            sample_rate=sample_rate,
        )
        register_tasks(app, detection)
        return app

    @staticmethod
    async def _drain(app: procrastinate.App, recover: bool = False) -> None:
        async with app.open_async():
            if recover:
                await retry_jobs_of_dead_workers(app)
            await app.run_worker_async(
                wait=False, install_signal_handlers=False, listen_notify=False
            )


@pytest.fixture
def rig(clean_database: Engine) -> Iterator[Rig]:
    settings = Settings(
        _env_file=None,
        database_url=clean_database.url.render_as_string(hide_password=False),
        app_version="test",
    )
    app = make_job_app(settings)
    with app.open():
        yield Rig(engine=clean_database, settings=settings, jobs=QueuedDetectionJobs(app))


def _task(*, flagged: bool = False) -> JudgeTask:
    return JudgeTask(
        run_id=uuid.uuid4(),
        turn=JudgedTurn(
            question="耳機保固多久？",
            tool_outputs=(
                ToolOutput(
                    tool="search_knowledge",
                    arguments=json.dumps({"query": "耳機的保固期限"}, ensure_ascii=False),
                    content="[K1]\n耳機類產品保固 12 個月。",
                ),
            ),
            answer="耳機保固 12 個月 [K1]。",
        ),
        flagged=flagged,
    )


def test_queued_judge_task_is_judged_by_the_worker(rig: Rig) -> None:
    task = _task()
    rig.jobs.judge(task)

    rig.work(ScriptedJudgeModel())

    assert rig.judge_scores(task.run_id) == dict.fromkeys(JUDGE_KEYS, 1)
    assert rig.queue.added == []
    assert rig.job_states() == [("judge_turn", "succeeded", 1)]


def test_judge_sees_the_turn_exactly_as_it_was_queued(rig: Rig) -> None:
    task = _task()
    rig.jobs.judge(task)
    model = ScriptedJudgeModel()

    rig.work(model)

    assert model.user_prompts[SignalKey.GROUNDEDNESS] == next(
        judge for judge in JUDGES if judge.key is SignalKey.GROUNDEDNESS
    ).user_prompt(task.turn)


def test_flagged_turn_reaches_the_review_queue_once_across_judge_and_user_signals(
    rig: Rig,
) -> None:
    task = _task()
    rig.jobs.judge(task)
    rig.jobs.request_review(task.run_id)
    rig.jobs.request_review(task.run_id)

    rig.work(ScriptedJudgeModel(groundedness=fail("回覆的 24 個月沒有依據。")))
    rig.jobs.request_review(task.run_id)
    rig.work(ScriptedJudgeModel())

    assert rig.queue.added == [task.run_id]
    assert [state for _, state, _ in rig.job_states()] == ["succeeded"] * 3


def test_malformed_judge_output_leaves_the_job_to_retry_and_writes_nothing(rig: Rig) -> None:
    task = _task()
    rig.jobs.judge(task)

    rig.work(ScriptedJudgeModel(answer_relevance="我覺得還可以"))

    assert rig.job_states() == [("judge_turn", "todo", 1)]
    assert rig.sink.for_run(task.run_id) == []
    assert rig.queue.added == []


def test_retried_job_finishes_without_repeating_judges_or_queue_entries(rig: Rig) -> None:
    task = _task()
    rig.jobs.judge(task)
    first = ScriptedJudgeModel(
        context_sufficiency=fail("段落沒有寫耳機。"), answer_relevance="我覺得還可以"
    )
    rig.work(first)
    rig.update_jobs("scheduled_at = now()")
    second = ScriptedJudgeModel(context_sufficiency=PASS)

    rig.work(second)

    assert second.calls == [SignalKey.ANSWER_RELEVANCE]
    assert rig.judge_scores(task.run_id) == {
        SignalKey.CONTEXT_SUFFICIENCY: 0,
        SignalKey.GROUNDEDNESS: 1,
        SignalKey.ANSWER_RELEVANCE: 1,
    }
    assert rig.queue.added == [task.run_id]
    assert rig.job_states() == [("judge_turn", "succeeded", 2)]


def test_job_whose_worker_died_before_reporting_success_is_rerun_without_a_second_entry(
    rig: Rig,
) -> None:
    task = _task()
    rig.jobs.judge(task)
    rig.work(ScriptedJudgeModel(groundedness=fail("回覆的 24 個月沒有依據。")))
    assert rig.queue.added == [task.run_id]
    rig.update_jobs("status = 'doing', worker_id = null")

    rig.recover_and_work(ScriptedJudgeModel())

    assert rig.queue.added == [task.run_id]
    assert rig.job_states()[0][1] == "succeeded"


def test_unsampled_turn_waits_until_a_user_signal_flags_it(rig: Rig) -> None:
    task = _task()
    rig.jobs.judge(task)
    rig.work(ScriptedJudgeModel(), sample_rate=0)
    assert rig.sink.for_run(task.run_id) == []

    rig.jobs.request_review(task.run_id)
    rig.work(ScriptedJudgeModel(), sample_rate=0)

    assert rig.judge_scores(task.run_id) == dict.fromkeys(JUDGE_KEYS, 1)
    assert rig.queue.added == [task.run_id]


@asynccontextmanager
async def _services(rig: Rig, model: ScriptedChatModel) -> AsyncIterator[Services]:
    embedder = VectorsByText({}, default=direction(0.0, 0.0, 1.0))
    retriever = Retriever(rig.engine, embedder, ScoresByContent({}))
    yield Services(
        agent=Agent.build(
            settings=rig.settings,
            engine=rig.engine,
            model=model,
            tools=AgentTools(rig.engine, retriever),
            checkpointer=InMemorySaver(),
            tracing=None,
        ),
        turn_log=TurnLog(rig.engine, embedder, rig.settings.rephrase_similarity_threshold),
        feedback=rig.sink,
        jobs=rig.jobs,
        answers=AnswerIndex(rig.engine, embedder, Path("kb"), "test"),
        retriever=retriever,
        tracing=None,
    )


def _chat_run_id(client: TestClient, message: str) -> uuid.UUID:
    body = client.post("/api/chat", json={"message": message}).text
    started = body.split("\n\n")[0].split("\n")[1].removeprefix("data: ")
    return uuid.UUID(json.loads(started)["run_id"])


def test_chat_turn_and_thumbs_down_end_up_judged_and_queued_once(rig: Rig) -> None:
    model = ScriptedChatModel(replies=[AIMessage("您好。"), AIMessage("您好。")])
    with TestClient(create_app(rig.settings, _services(rig, model))) as client:
        disliked = _chat_run_id(client, "嗨")
        clean = _chat_run_id(client, "哈囉")
        client.post("/api/feedback", json={"run_id": str(disliked), "score": 0})
        client.post("/api/feedback", json={"run_id": str(disliked), "score": 0})

    rig.work(ScriptedJudgeModel())

    assert rig.judge_scores(disliked) == dict.fromkeys(JUDGE_KEYS, 1)
    assert rig.judge_scores(clean) == dict.fromkeys(JUDGE_KEYS, 1)
    assert rig.queue.added == [disliked]


class RecordingLoop:
    def __init__(self, busy_runs: int = 0) -> None:
        self.runs = 0
        self.asked_for: list[uuid.UUID | None] = []
        self._busy_runs = busy_runs

    def run(self, only: uuid.UUID | None = None) -> LoopReport:
        self.runs += 1
        self.asked_for.append(only)
        if self._busy_runs > 0:
            self._busy_runs -= 1
            return LoopReport(skipped="another run of the loop holds the lock")
        return LoopReport()


def test_periodic_job_advances_review_cases_with_the_loop_it_was_given(rig: Rig) -> None:
    loop = RecordingLoop()
    app = make_job_app(rig.settings)
    detection = Detection(
        store=DetectionStore(rig.engine),
        judge_model=ScriptedJudgeModel(),
        feedback=rig.sink,
        review_queue=rig.queue,
        sample_rate=1.0,
    )
    register_tasks(app, detection, loop)
    with app.open():
        app.configure_task(ADVANCE_REVIEW_CASES).defer(timestamp=0)

    asyncio.run(Rig._drain(app))

    assert loop.runs >= 1


def test_periodic_job_does_nothing_without_a_loop(rig: Rig) -> None:
    app = rig._worker_app(ScriptedJudgeModel(), sample_rate=1.0)
    with app.open():
        app.configure_task(ADVANCE_REVIEW_CASES).defer(timestamp=0)

    asyncio.run(Rig._drain(app))

    with rig.engine.connect() as connection:
        status = connection.execute(
            text(
                "select status::text from procrastinate.procrastinate_jobs "
                "where task_name = 'advance_review_cases' order by id limit 1"
            )
        ).scalar_one()
    assert status == "succeeded"


def _app_with_loop(rig: Rig, loop: RecordingLoop | None) -> procrastinate.App:
    app = make_job_app(rig.settings)
    detection = Detection(
        store=DetectionStore(rig.engine),
        judge_model=ScriptedJudgeModel(),
        feedback=rig.sink,
        review_queue=rig.queue,
        sample_rate=1.0,
    )
    register_tasks(app, detection, loop)
    return app


def test_review_submitted_in_the_console_asks_the_loop_for_that_case_once(rig: Rig) -> None:
    loop = RecordingLoop()
    run_id = uuid.uuid4()
    rig.jobs.advance_case(run_id)
    rig.jobs.advance_case(run_id)

    asyncio.run(Rig._drain(_app_with_loop(rig, loop)))

    assert [asked for asked in loop.asked_for if asked is not None] == [run_id]
    assert ("advance_review_case", "succeeded", 1) in rig.job_states()


def test_job_for_one_case_is_retried_when_another_loop_run_holds_the_lock(rig: Rig) -> None:
    loop = RecordingLoop(busy_runs=1)
    run_id = uuid.uuid4()
    rig.jobs.advance_case(run_id)

    asyncio.run(Rig._drain(_app_with_loop(rig, loop)))

    assert ("advance_review_case", "todo", 1) in rig.job_states()

    rig.update_jobs("scheduled_at = now() where task_name = 'advance_review_case'")
    asyncio.run(Rig._drain(_app_with_loop(rig, loop)))

    assert ("advance_review_case", "succeeded", 2) in rig.job_states()
    assert loop.asked_for.count(run_id) == 2
