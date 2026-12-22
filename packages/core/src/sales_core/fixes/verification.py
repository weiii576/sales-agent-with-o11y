import uuid
from typing import Protocol

from sqlalchemy import Engine, select

from sales_core.agent.runner import Agent, TurnRequest
from sales_core.db.models import IndexState
from sales_core.fixes.case import Verification
from sales_core.judging.correctness import judge_correctness
from sales_core.judging.judges import JudgeModel

VERIFICATION_USER = "fix-verification"


class Verifier(Protocol):
    def verify(self, question: str, correction: str, expected_doc_id: str) -> Verification: ...


class AgentVerifier:
    def __init__(self, engine: Engine, untraced_agent: Agent, judge_model: JudgeModel) -> None:
        self._engine = engine
        self._agent = untraced_agent
        self._judge_model = judge_model

    def verify(self, question: str, correction: str, expected_doc_id: str) -> Verification:
        with self._engine.connect() as connection:
            index_version = connection.execute(select(IndexState.index_version)).scalar_one()
        outcome = self._agent.run(
            TurnRequest(
                run_id=uuid.uuid4(),
                thread_id=str(uuid.uuid4()),
                user_id=VERIFICATION_USER,
                message=question,
            )
        )
        retrieved = tuple(
            dict.fromkeys(
                passage.doc_id for record in outcome.searches for passage in record.passages
            )
        )
        verdict = judge_correctness(self._judge_model, question, correction, outcome.answer)
        return Verification(
            question=question,
            answer=outcome.answer,
            expected_doc_id=expected_doc_id,
            retrieved_doc_ids=retrieved,
            retrieval_passed=expected_doc_id in retrieved,
            correctness_passed=verdict.passed,
            correctness_reason=verdict.reason,
            judge_model=verdict.judged_by.model,
            prompt_version=verdict.judged_by.prompt_version,
            index_version=index_version,
        )
