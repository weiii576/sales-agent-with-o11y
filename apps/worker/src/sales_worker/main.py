import asyncio
import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import procrastinate
from sales_core.db.engine import make_engine
from sales_core.deepinfra import make_client
from sales_core.detection.jobs import JUDGE_TURN, REQUEST_REVIEW, make_job_app
from sales_core.detection.pipeline import Detection
from sales_core.detection.store import DetectionStore
from sales_core.detection.task import JudgeTask
from sales_core.feedback.langsmith import (
    LangSmithFeedbackSink,
    connect_review_queue,
    connect_tracing,
)
from sales_core.feedback.signals import DiscardingFeedbackSink
from sales_core.judging.deepinfra import DeepInfraJudgeModel
from sales_core.settings import Settings

logger = logging.getLogger(__name__)

RETRY_STALLED_JOBS = "retry_stalled_jobs"
RETRY = procrastinate.RetryStrategy(max_attempts=5, exponential_wait=4)


def register_tasks(app: procrastinate.App, detection: Detection) -> None:
    @app.task(name=JUDGE_TURN, retry=RETRY)
    def judge_turn(task: dict[str, Any]) -> None:
        parsed = JudgeTask.model_validate(task)
        with logged_failure(JUDGE_TURN, parsed.run_id):
            detection.judge_turn(parsed)

    @app.task(name=REQUEST_REVIEW, retry=RETRY)
    def request_review(run_id: str) -> None:
        with logged_failure(REQUEST_REVIEW, uuid.UUID(run_id)):
            detection.request_review(uuid.UUID(run_id))

    @app.periodic(cron="* * * * *")
    @app.task(name=RETRY_STALLED_JOBS, queueing_lock=RETRY_STALLED_JOBS)
    async def retry_stalled_jobs(timestamp: int) -> None:
        await retry_jobs_of_dead_workers(app)


@contextmanager
def logged_failure(task_name: str, run_id: uuid.UUID) -> Iterator[None]:
    try:
        yield
    except Exception as error:
        logger.error("%s for run %s failed: %s", task_name, run_id, type(error).__name__)
        raise


async def retry_jobs_of_dead_workers(app: procrastinate.App) -> None:
    for job in await app.job_manager.get_stalled_jobs():
        logger.warning("job %s of task %s stalled, it is retried", job.id, job.task_name)
        try:
            await app.job_manager.retry_job(job)
        except Exception:
            logger.exception("job %s could not be retried", job.id)


@contextmanager
def production_detection(settings: Settings) -> Iterator[Detection]:
    if settings.deepinfra_api_key is None:
        raise RuntimeError("DEEPINFRA_API_KEY is not set, the judges cannot call their model")
    engine = make_engine(settings)
    client = make_client(settings.deepinfra_api_key.get_secret_value())
    tracing = connect_tracing(settings)
    try:
        yield Detection(
            store=DetectionStore(engine),
            judge_model=DeepInfraJudgeModel(client, settings.judge_model),
            feedback=(LangSmithFeedbackSink(tracing) if tracing else DiscardingFeedbackSink()),
            review_queue=connect_review_queue(tracing, settings) if tracing else None,
            sample_rate=settings.judge_sample_rate,
        )
    finally:
        client.close()
        engine.dispose()


async def run_worker(app: procrastinate.App) -> None:
    async with app.open_async():
        await retry_jobs_of_dead_workers(app)
        await app.run_worker_async()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("procrastinate").setLevel(logging.CRITICAL)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = Settings()
    app = make_job_app(settings)
    with production_detection(settings) as detection:
        register_tasks(app, detection)
        asyncio.run(run_worker(app))


if __name__ == "__main__":
    main()
