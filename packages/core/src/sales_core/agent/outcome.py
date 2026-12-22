import enum
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, ToolMessage
from pydantic import BaseModel, ConfigDict

from sales_core.db.models import SourceType

_MARKER = re.compile(r"\[(K\d+)\]")


class ToolName(enum.StrEnum):
    SEARCH_KNOWLEDGE = "search_knowledge"
    LOOKUP_PRODUCT = "lookup_product"
    CREATE_LEAD = "create_lead"


class Passage(BaseModel):
    model_config = ConfigDict(frozen=True)

    marker: str
    chunk_id: str
    doc_id: str
    source_type: SourceType
    title: str
    score: float


class SearchRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    query: str
    passages: tuple[Passage, ...]


class ToolOutput(BaseModel):
    model_config = ConfigDict(frozen=True)

    tool: str
    arguments: str
    content: str


@dataclass(frozen=True)
class Citation:
    marker: str
    chunk_id: str
    doc_id: str
    title: str


@dataclass(frozen=True)
class TurnOutcome:
    answer: str
    citations: tuple[Citation, ...]
    abstained: bool
    tools_called: tuple[ToolName, ...]
    searches: tuple[SearchRecord, ...]
    tool_outputs: tuple[ToolOutput, ...]
    earlier_questions: tuple[str, ...] = ()
    earlier_tool_outputs: tuple[ToolOutput, ...] = ()


def search_records(messages: Sequence[AnyMessage]) -> tuple[SearchRecord, ...]:
    return tuple(
        SearchRecord.model_validate(message.artifact)
        for message in messages
        if isinstance(message, ToolMessage)
        and message.name == ToolName.SEARCH_KNOWLEDGE
        and message.artifact is not None
    )


def passages_issued(messages: Sequence[AnyMessage]) -> int:
    return sum(len(record.passages) for record in search_records(messages))


EARLIER_QUESTIONS_KEPT = 3
EARLIER_TOOL_OUTPUTS_KEPT = 6


def _turn_start(messages: Sequence[AnyMessage]) -> int:
    return max(index for index, message in enumerate(messages) if isinstance(message, HumanMessage))


def current_turn(messages: Sequence[AnyMessage]) -> Sequence[AnyMessage]:
    return messages[_turn_start(messages) :]


def earlier_turns(messages: Sequence[AnyMessage]) -> Sequence[AnyMessage]:
    return messages[: _turn_start(messages)]


def citations(answer: str, messages: Sequence[AnyMessage]) -> tuple[Citation, ...]:
    issued = {
        passage.marker: passage
        for record in search_records(messages)
        for passage in record.passages
    }
    cited = dict.fromkeys(marker for marker in _MARKER.findall(answer) if marker in issued)
    return tuple(
        Citation(
            marker=marker,
            chunk_id=issued[marker].chunk_id,
            doc_id=issued[marker].doc_id,
            title=issued[marker].title,
        )
        for marker in cited
    )


def tool_outputs(turn: Sequence[AnyMessage]) -> tuple[ToolOutput, ...]:
    arguments = {
        call["id"]: json.dumps(call["args"], ensure_ascii=False, sort_keys=True)
        for message in turn
        if isinstance(message, AIMessage)
        for call in message.tool_calls
    }
    return tuple(
        ToolOutput(
            tool=message.name or "unknown",
            arguments=arguments.get(message.tool_call_id, "{}"),
            content=str(message.text),
        )
        for message in turn
        if isinstance(message, ToolMessage)
    )


def turn_outcome(messages: Sequence[AnyMessage], abstained: bool) -> TurnOutcome:
    turn = current_turn(messages)
    earlier = earlier_turns(messages)
    final = turn[-1]
    if not isinstance(final, AIMessage) or final.tool_calls:
        raise ValueError("the turn did not end with an answer from the model")
    answer = str(final.text)
    return TurnOutcome(
        answer=answer,
        citations=citations(answer, messages),
        abstained=abstained,
        tools_called=tuple(
            ToolName(call["name"])
            for message in turn
            if isinstance(message, AIMessage)
            for call in message.tool_calls
            if call["name"] in ToolName
        ),
        searches=search_records(turn),
        tool_outputs=tool_outputs(turn),
        earlier_questions=tuple(
            str(message.text) for message in earlier if isinstance(message, HumanMessage)
        )[-EARLIER_QUESTIONS_KEPT:],
        earlier_tool_outputs=tool_outputs(earlier)[-EARLIER_TOOL_OUTPUTS_KEPT:],
    )
