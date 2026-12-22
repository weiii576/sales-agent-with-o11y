import uuid

from sqlalchemy import Engine, delete, func, select, update
from sqlalchemy.dialects.postgresql import insert

from sales_core.db.models import HeldJudgeTask, JudgeVerdict, ReviewRequest
from sales_core.detection.task import JudgeTask
from sales_core.feedback.signals import JudgedBy, SignalKey
from sales_core.judging.judges import Verdict


class DetectionStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def verdicts(self, run_id: uuid.UUID) -> dict[SignalKey, Verdict]:
        with self._engine.connect() as connection:
            rows = connection.execute(
                select(JudgeVerdict).where(JudgeVerdict.run_id == run_id)
            ).all()
        return {
            SignalKey(row.judge): Verdict(
                SignalKey(row.judge),
                row.passed,
                row.reason,
                JudgedBy(row.judge_model, row.prompt_version),
            )
            for row in rows
        }

    def save_verdict(self, run_id: uuid.UUID, verdict: Verdict) -> None:
        statement = insert(JudgeVerdict).values(
            run_id=run_id,
            judge=verdict.key,
            passed=verdict.passed,
            reason=verdict.reason,
            judge_model=verdict.judged_by.model,
            prompt_version=verdict.judged_by.prompt_version,
        )
        with self._engine.begin() as connection:
            connection.execute(statement.on_conflict_do_nothing())

    def hold(self, task: JudgeTask) -> None:
        statement = insert(HeldJudgeTask).values(
            run_id=task.run_id, task=task.model_dump(mode="json")
        )
        with self._engine.begin() as connection:
            connection.execute(statement.on_conflict_do_nothing())

    def held_task(self, run_id: uuid.UUID) -> JudgeTask | None:
        with self._engine.connect() as connection:
            task = connection.execute(
                select(HeldJudgeTask.task).where(HeldJudgeTask.run_id == run_id)
            ).scalar_one_or_none()
        return None if task is None else JudgeTask.model_validate(task)

    def release(self, run_id: uuid.UUID) -> None:
        with self._engine.begin() as connection:
            connection.execute(delete(HeldJudgeTask).where(HeldJudgeTask.run_id == run_id))

    def record_review_request(self, run_id: uuid.UUID) -> None:
        with self._engine.begin() as connection:
            connection.execute(insert(ReviewRequest).values(run_id=run_id).on_conflict_do_nothing())

    def review_requested(self, run_id: uuid.UUID) -> bool:
        with self._engine.connect() as connection:
            found = connection.execute(
                select(ReviewRequest.run_id).where(ReviewRequest.run_id == run_id)
            ).first()
        return found is not None

    def queued(self, run_id: uuid.UUID) -> bool:
        with self._engine.connect() as connection:
            found = connection.execute(
                select(ReviewRequest.run_id).where(
                    ReviewRequest.run_id == run_id, ReviewRequest.queued_at.is_not(None)
                )
            ).first()
        return found is not None

    def mark_queued(self, run_id: uuid.UUID) -> None:
        with self._engine.begin() as connection:
            connection.execute(
                update(ReviewRequest)
                .where(ReviewRequest.run_id == run_id, ReviewRequest.queued_at.is_(None))
                .values(queued_at=func.now())
            )
