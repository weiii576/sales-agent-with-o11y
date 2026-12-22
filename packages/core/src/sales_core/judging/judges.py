import enum
import hashlib
import json
from dataclasses import dataclass
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from sales_core.agent.outcome import ToolOutput
from sales_core.agent.text import to_traditional
from sales_core.feedback.signals import JudgedBy, Signal, SignalKey
from sales_core.judging import prompts

NO_TOOL_OUTPUT = "（這一輪沒有呼叫任何工具，沒有任何工具回傳的內容。）"


class JudgedTurn(BaseModel):
    model_config = ConfigDict(frozen=True)

    question: str
    tool_outputs: tuple[ToolOutput, ...]
    answer: str
    earlier_questions: tuple[str, ...] = ()
    earlier_tool_outputs: tuple[ToolOutput, ...] = ()


class Section(enum.StrEnum):
    QUESTION = "顧客這一輪的訊息"
    CONTEXT = "工具回傳的全部內容"
    ANSWER = "客服的回覆"


@dataclass(frozen=True)
class Judge:
    key: SignalKey
    instructions: str
    sections: tuple[Section, ...]

    @property
    def system_prompt(self) -> str:
        return f"{self.instructions}\n\n{prompts.OUTPUT_FORMAT}"

    @property
    def prompt_version(self) -> str:
        digest = hashlib.sha256()
        for part in (self.system_prompt, self.user_prompt(_SAMPLE_TURN), NO_TOOL_OUTPUT):
            digest.update(part.encode("utf-8"))
            digest.update(b"\x00")
        return digest.hexdigest()[:12]

    def user_prompt(self, turn: JudgedTurn) -> str:
        bodies = {
            Section.QUESTION: _question(turn),
            Section.CONTEXT: _context(turn),
            Section.ANSWER: turn.answer,
        }
        return "\n\n".join(f"【{section}】\n{bodies[section]}" for section in self.sections)


_SAMPLE_TURN = JudgedTurn(
    question="question",
    tool_outputs=(ToolOutput(tool="tool", arguments="{}", content="content"),),
    earlier_questions=("earlier question",),
    earlier_tool_outputs=(ToolOutput(tool="tool", arguments="{}", content="earlier"),),
    answer="answer",
)

JUDGES: tuple[Judge, ...] = (
    Judge(
        SignalKey.CONTEXT_SUFFICIENCY,
        prompts.CONTEXT_SUFFICIENCY,
        (Section.QUESTION, Section.CONTEXT),
    ),
    Judge(SignalKey.GROUNDEDNESS, prompts.GROUNDEDNESS, (Section.CONTEXT, Section.ANSWER)),
    Judge(SignalKey.ANSWER_RELEVANCE, prompts.ANSWER_RELEVANCE, (Section.QUESTION, Section.ANSWER)),
)


@dataclass(frozen=True)
class Completion:
    text: str
    cost_usd: float


class JudgeModel(Protocol):
    @property
    def name(self) -> str: ...

    def complete(self, system_prompt: str, user_prompt: str) -> Completion: ...


class JudgeOutputError(ValueError):
    pass


class _JudgeOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1)
    verdict: Literal["pass", "fail"]


@dataclass(frozen=True)
class Verdict:
    key: SignalKey
    passed: bool
    reason: str
    judged_by: JudgedBy

    def as_signal(self) -> Signal:
        return Signal(self.key, int(self.passed), self.reason, self.judged_by)


def _question(turn: JudgedTurn) -> str:
    if not turn.earlier_questions:
        return turn.question
    earlier = "\n".join(f"- {question}" for question in turn.earlier_questions)
    return f"{turn.question}\n\n〔同一段對話裡顧客先前的訊息，由舊到新〕\n{earlier}"


def _calls(label: str, tool_outputs: tuple[ToolOutput, ...]) -> str:
    return "\n\n".join(
        f"〔{label} {number}〕{output.tool} {output.arguments}\n{output.content}"
        for number, output in enumerate(tool_outputs, start=1)
    )


def _context(turn: JudgedTurn) -> str:
    parts = []
    if turn.tool_outputs:
        parts.append(_calls("這一輪的工具呼叫", turn.tool_outputs))
    if turn.earlier_tool_outputs:
        parts.append(_calls("先前幾輪的工具呼叫", turn.earlier_tool_outputs))
    if not turn.tool_outputs:
        parts.insert(0, NO_TOOL_OUTPUT)
    return "\n\n".join(parts)


def parse_judge_output(text: str) -> tuple[bool, str]:
    start = text.find("{")
    if start == -1:
        raise JudgeOutputError(f"the judge returned no JSON object: {text[:200]!r}")
    try:
        first_object, end = json.JSONDecoder().raw_decode(text, start)
        output = _JudgeOutput.model_validate(first_object)
    except (json.JSONDecodeError, ValidationError) as error:
        raise JudgeOutputError(f"the judge returned malformed output: {text[:200]!r}") from error
    if text[end:].strip().strip("`"):
        raise JudgeOutputError(f"the judge wrote text after its verdict: {text[:200]!r}")
    return output.verdict == "pass", to_traditional(output.reason.strip())


def judge_turn(model: JudgeModel, judge: Judge, turn: JudgedTurn) -> Verdict:
    completion = model.complete(judge.system_prompt, judge.user_prompt(turn))
    passed, reason = parse_judge_output(completion.text)
    return Verdict(judge.key, passed, reason, JudgedBy(model.name, judge.prompt_version))
