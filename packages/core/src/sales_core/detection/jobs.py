import uuid
from typing import Protocol

import procrastinate
from procrastinate import exceptions

from sales_core.detection.task import JudgeTask
from sales_core.settings import Settings

JOB_SCHEMA = "procrastinate"
JUDGE_TURN = "judge_turn"
REQUEST_REVIEW = "request_review"
ADVANCE_REVIEW_CASE = "advance_review_case"


class DetectionJobs(Protocol):
    def judge(self, task: JudgeTask) -> None: ...

    def request_review(self, run_id: uuid.UUID) -> None: ...

    def advance_case(self, run_id: uuid.UUID) -> None: ...


def make_job_app(settings: Settings) -> procrastinate.App:
    conninfo = str(settings.database_url).replace("postgresql+psycopg://", "postgresql://", 1)
    return procrastinate.App(
        connector=procrastinate.PsycopgConnector(
            conninfo=conninfo, kwargs={"options": f"-c search_path={JOB_SCHEMA}"}
        )
    )


class JobSchemaMissingError(RuntimeError):
    pass


class QueuedDetectionJobs:
    def __init__(self, app: procrastinate.App) -> None:
        if not app.check_connection():
            raise JobSchemaMissingError("the job queue tables are missing, run make migrate")
        self._app = app

    def judge(self, task: JudgeTask) -> None:
        self._app.configure_task(JUDGE_TURN, lock=str(task.run_id)).defer(
            task=task.model_dump(mode="json")
        )

    def request_review(self, run_id: uuid.UUID) -> None:
        try:
            self._app.configure_task(
                REQUEST_REVIEW, lock=str(run_id), queueing_lock=f"{REQUEST_REVIEW}:{run_id}"
            ).defer(run_id=str(run_id))
        except exceptions.AlreadyEnqueued:
            return

    def advance_case(self, run_id: uuid.UUID) -> None:
        try:
            self._app.configure_task(
                ADVANCE_REVIEW_CASE, queueing_lock=f"{ADVANCE_REVIEW_CASE}:{run_id}"
            ).defer(run_id=str(run_id))
        except exceptions.AlreadyEnqueued:
            return
