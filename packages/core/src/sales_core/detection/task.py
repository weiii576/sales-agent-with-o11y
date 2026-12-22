import uuid

from pydantic import BaseModel, ConfigDict

from sales_core.agent.outcome import TurnOutcome
from sales_core.judging.judges import JudgedTurn


class JudgeTask(BaseModel):
    model_config = ConfigDict(frozen=True)

    run_id: uuid.UUID
    turn: JudgedTurn
    flagged: bool


def judge_task(run_id: uuid.UUID, question: str, outcome: TurnOutcome, flagged: bool) -> JudgeTask:
    return JudgeTask(
        run_id=run_id,
        turn=JudgedTurn(
            question=question, tool_outputs=outcome.tool_outputs, answer=outcome.answer
        ),
        flagged=flagged,
    )
