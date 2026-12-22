import hashlib
import logging
import uuid
from typing import Protocol

from sales_core.detection.store import DetectionStore
from sales_core.detection.task import JudgeTask
from sales_core.feedback.signals import FeedbackSink, ReviewFlag, write_signals
from sales_core.judging.judges import JUDGES, JudgeModel, judge_turn

logger = logging.getLogger(__name__)


class ReviewQueue(Protocol):
    def add(self, run_id: uuid.UUID) -> None: ...


def sampled(run_id: uuid.UUID, rate: float) -> bool:
    draw = int.from_bytes(hashlib.blake2b(run_id.bytes, digest_size=8).digest())
    return draw < rate * 2**64


class Detection:
    def __init__(
        self,
        *,
        store: DetectionStore,
        judge_model: JudgeModel,
        feedback: FeedbackSink,
        review_queue: ReviewQueue | None,
        sample_rate: float,
    ) -> None:
        self._store = store
        self._judge_model = judge_model
        self._feedback = feedback
        self._review_queue = review_queue
        self._sample_rate = sample_rate

    def judge_turn(self, task: JudgeTask) -> None:
        self._store.hold(task)
        if task.flagged:
            self._store.record_review_request(task.run_id)
        if not self._must_judge(task):
            logger.info("run %s was not sampled, its judge task is held", task.run_id)
            return
        self._judge_then_queue(task)

    def request_review(self, run_id: uuid.UUID) -> None:
        self._store.record_review_request(run_id)
        held = self._store.held_task(run_id)
        if held is None:
            self._send_to_review(run_id)
        else:
            self._judge_then_queue(held)

    def _judge_then_queue(self, task: JudgeTask) -> None:
        try:
            flags = self._judge(task)
        except Exception:
            if self._store.review_requested(task.run_id):
                self._send_to_review(task.run_id)
            raise
        if flags or self._store.review_requested(task.run_id):
            self._send_to_review(task.run_id)

    def _must_judge(self, task: JudgeTask) -> bool:
        return (
            task.flagged
            or sampled(task.run_id, self._sample_rate)
            or self._store.review_requested(task.run_id)
        )

    def _judge(self, task: JudgeTask) -> tuple[ReviewFlag, ...]:
        verdicts = self._store.verdicts(task.run_id)
        for judge in JUDGES:
            if judge.key in verdicts:
                continue
            verdict = judge_turn(self._judge_model, judge, task.turn)
            self._store.save_verdict(task.run_id, verdict)
            verdicts[judge.key] = verdict
            logger.info(
                "run %s %s = %d by %s prompt %s",
                task.run_id,
                verdict.key,
                verdict.passed,
                verdict.judged_by.model,
                verdict.judged_by.prompt_version,
            )
        flags = write_signals(
            self._feedback, task.run_id, [verdicts[judge.key].as_signal() for judge in JUDGES]
        )
        self._store.release(task.run_id)
        return flags

    def _send_to_review(self, run_id: uuid.UUID) -> None:
        self._store.record_review_request(run_id)
        if self._review_queue is None:
            logger.info("run %s needs review, no review queue is configured", run_id)
            return
        if self._store.queued(run_id):
            return
        self._review_queue.add(run_id)
        self._store.mark_queued(run_id)
        logger.info("run %s was added to the review queue", run_id)
