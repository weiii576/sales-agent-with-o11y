import uuid
from types import SimpleNamespace
from typing import Any, cast

from langsmith import Client
from sales_core.feedback.langsmith import Tracing
from sales_sim.review import LangSmithReviewBoard, ReviewRow

PROJECT_ID = uuid.uuid4()
OURS, THEIRS, UNFLAGGED = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()


class FeedbackClient:
    def __init__(self, feedback: list[SimpleNamespace]) -> None:
        self._feedback = feedback
        self.listed: list[dict[str, Any]] = []
        self.created: list[dict[str, Any]] = []

    def list_feedback(self, **request: Any) -> list[SimpleNamespace]:
        self.listed.append(request)
        return self._feedback

    def create_feedback(self, **request: Any) -> None:
        self.created.append(request)


def _board(client: FeedbackClient) -> LangSmithReviewBoard:
    return LangSmithReviewBoard(
        Tracing(client=cast(Client, client), project_name="test", project_id=PROJECT_ID)
    )


def _flag(run_id: uuid.UUID, session_id: uuid.UUID) -> SimpleNamespace:
    return SimpleNamespace(run_id=run_id, key="needs_review", session_id=session_id)


def test_flags_are_read_only_for_the_runs_asked_about_in_this_project() -> None:
    client = FeedbackClient(
        [_flag(OURS, PROJECT_ID), _flag(THEIRS, PROJECT_ID), _flag(UNFLAGGED, uuid.uuid4())]
    )

    flagged = _board(client).flagged([OURS, UNFLAGGED])

    assert flagged == frozenset({OURS})
    assert client.listed == [{"run_ids": [OURS, UNFLAGGED], "feedback_key": ["needs_review"]}]


def test_no_runs_means_no_question_to_langsmith() -> None:
    client = FeedbackClient([_flag(THEIRS, PROJECT_ID)])

    assert _board(client).flagged([]) == frozenset()
    assert client.listed == []


def test_review_row_is_written_once_per_run_and_key_however_often_it_is_sent() -> None:
    client = FeedbackClient([])
    row = ReviewRow(OURS, "is_wrong", 1, "是", "模擬審核：這筆審核結果由模擬器寫入，不是人工審核。")

    _board(client).write(row)
    _board(client).write(row)
    _board(client).write(ReviewRow(OURS, "correction", None, "正確答案", row.comment))

    first, second, third = client.created
    assert first == second
    assert first["feedback_id"] != third["feedback_id"]
    assert (first["trace_id"], first["session_id"]) == (OURS, PROJECT_ID)
    assert (first["key"], first["score"], first["value"]) == ("is_wrong", 1, "是")
    assert first["comment"] == row.comment
    assert (third["score"], third["value"]) == (None, "正確答案")
