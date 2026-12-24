import asyncio
import logging
import threading
import uuid
from collections.abc import Coroutine
from dataclasses import dataclass
from functools import cache
from typing import Any

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.tracers import LangChainTracer
from langsmith import Client, NotFoundError
from langsmith.anonymizer import create_anonymizer

from sales_core.agent.text import mask_contact_details
from sales_core.feedback.signals import ReviewFlag, Signal, SignalKey
from sales_core.settings import Settings

logger = logging.getLogger(__name__)

_ANONYMIZER_DEPTH = 32


@dataclass(frozen=True)
class Tracing:
    client: Client
    project_name: str
    project_id: uuid.UUID
    project_url: str | None = None

    def trace_url(self, run_id: uuid.UUID) -> str | None:
        if self.project_url is None:
            return None
        return f"{self.project_url}/trace/{run_id}/run/{run_id}"

    def callbacks(self) -> list[BaseCallbackHandler]:
        return [LangChainTracer(project_name=self.project_name, client=self.client)]


def connect_tracing(settings: Settings) -> Tracing | None:
    if settings.langsmith_api_key is None:
        return None
    client = Client(
        api_url=settings.langsmith_endpoint,
        api_key=settings.langsmith_api_key.get_secret_value(),
        anonymizer=create_anonymizer(
            lambda text, _path: mask_contact_details(text), max_depth=_ANONYMIZER_DEPTH
        ),
    )
    project = client.create_project(settings.langsmith_project, upsert=True)
    return Tracing(
        client=client,
        project_name=settings.langsmith_project,
        project_id=project.id,
        project_url=project.url,
    )


def _source_info(signal: Signal) -> dict[str, str] | None:
    if signal.judged_by is None:
        return None
    return {
        "judge_model": signal.judged_by.model,
        "judge_prompt_version": signal.judged_by.prompt_version,
    }


class LangSmithFeedbackSink:
    def __init__(self, tracing: Tracing) -> None:
        self._tracing = tracing

    def write(self, run_id: uuid.UUID, signal: Signal) -> None:
        self._create(run_id, signal, identity=signal.key)

    def flag(self, run_id: uuid.UUID, flag: ReviewFlag) -> None:
        self._create(run_id, flag.as_signal(), identity=f"{SignalKey.NEEDS_REVIEW}:{flag.trigger}")

    def _create(self, run_id: uuid.UUID, signal: Signal, identity: str) -> None:
        self._tracing.client.create_feedback(
            key=signal.key,
            score=signal.score,
            comment=mask_contact_details(signal.comment) if signal.comment else None,
            trace_id=run_id,
            session_id=self._tracing.project_id,
            feedback_id=uuid.uuid5(run_id, identity),
            feedback_source_type="model" if signal.judged_by else "api",
            source_info=_source_info(signal),
            extend_trace_retention=False,
        )


@cache
def _langsmith_loop() -> asyncio.AbstractEventLoop:
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, name="langsmith-async-calls", daemon=True).start()
    return loop


def run_on_langsmith_loop[T](call: Coroutine[Any, Any, T]) -> T:
    return asyncio.run_coroutine_threadsafe(call, _langsmith_loop()).result()


class LangSmithReviewQueue:
    def __init__(self, tracing: Tracing, queue_id: uuid.UUID, extend_trace_retention: bool) -> None:
        self._tracing = tracing
        self._queue_id = queue_id
        self._extend_trace_retention = extend_trace_retention

    def add(self, run_id: uuid.UUID) -> None:
        run_on_langsmith_loop(self._add(run_id))

    async def _add(self, run_id: uuid.UUID) -> None:
        await self._tracing.client.annotation_queues.items.create(
            str(self._queue_id),
            items=[
                {
                    "item_type": "RUN",
                    "run_id": str(run_id),
                    "session_id": str(self._tracing.project_id),
                }
            ],
            extend_trace_retention=self._extend_trace_retention,
        )

    def remove(self, run_id: uuid.UUID) -> None:
        try:
            run_on_langsmith_loop(
                self._tracing.client.annotation_queues.items.delete_all(
                    str(self._queue_id), run_ids=[str(run_id)]
                )
            )
        except NotFoundError:
            logger.info("run %s is not in the review queue, there is nothing to remove", run_id)


class ReviewQueueMissingError(RuntimeError):
    pass


class DuplicateQueueNameError(RuntimeError):
    pass


def find_queue_id(tracing: Tracing, name: str) -> uuid.UUID | None:
    matches = [
        queue.id for queue in tracing.client.list_annotation_queues(name=name) if queue.name == name
    ]
    if len(matches) > 1:
        raise DuplicateQueueNameError(
            f"LangSmith has {len(matches)} annotation queues named {name!r}, delete all but one"
        )
    return matches[0] if matches else None


def connect_review_queue(tracing: Tracing, settings: Settings) -> LangSmithReviewQueue:
    queue_id = find_queue_id(tracing, settings.review_queue_name)
    if queue_id is None:
        raise ReviewQueueMissingError(
            f"LangSmith has no annotation queue named {settings.review_queue_name!r}, "
            "run make langsmith-setup"
        )
    return LangSmithReviewQueue(tracing, queue_id, settings.review_extends_trace_retention)
