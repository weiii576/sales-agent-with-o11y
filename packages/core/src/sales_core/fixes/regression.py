import uuid

import yaml
from pydantic import BaseModel, ConfigDict

from sales_core.db.models import FailureType
from sales_core.fixes.case import DocumentEdit, ReviewCase

REGRESSION_DIR = "evals/regression"


class RegressionExample(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    question: str
    expected_doc_ids: list[str]
    answer: str | None
    should_abstain: bool
    failure_type: FailureType
    source_trace_id: uuid.UUID


def regression_example(case: ReviewCase, edit: DocumentEdit | None = None) -> RegressionExample:
    if case.question is None:
        raise ValueError(f"case {case.run_id} has no rewritten question yet")
    expected = [edit.doc_id] if edit else [case.expected_doc] if case.expected_doc else []
    return RegressionExample(
        id=f"R-{case.run_id}",
        question=case.question,
        expected_doc_ids=expected,
        answer=case.correction,
        should_abstain=case.failure_type is FailureType.OUT_OF_SCOPE,
        failure_type=case.failure_type,
        source_trace_id=case.run_id,
    )


def example_path(example: RegressionExample) -> str:
    return f"{REGRESSION_DIR}/{example.id}.yaml"


def render_example(example: RegressionExample) -> str:
    return yaml.safe_dump(example.model_dump(mode="json"), allow_unicode=True, sort_keys=False)
