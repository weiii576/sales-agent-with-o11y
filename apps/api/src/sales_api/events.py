import uuid
from typing import Literal

from pydantic import BaseModel
from sales_core.agent.outcome import ToolName, TurnOutcome


class StartedEvent(BaseModel):
    event: Literal["started"] = "started"
    run_id: uuid.UUID
    thread_id: str


class TokenEvent(BaseModel):
    event: Literal["token"] = "token"
    text: str


class ToolEvent(BaseModel):
    event: Literal["tool"] = "tool"
    name: ToolName


class CitationView(BaseModel):
    marker: str
    doc_id: str
    title: str


class FinalEvent(BaseModel):
    event: Literal["final"] = "final"
    answer: str
    citations: list[CitationView]
    abstained: bool


class ErrorEvent(BaseModel):
    event: Literal["error"] = "error"
    message: str


type ChatEvent = StartedEvent | TokenEvent | ToolEvent | FinalEvent | ErrorEvent


def final_event(outcome: TurnOutcome) -> FinalEvent:
    return FinalEvent(
        answer=outcome.answer,
        citations=[
            CitationView(marker=citation.marker, doc_id=citation.doc_id, title=citation.title)
            for citation in outcome.citations
        ],
        abstained=outcome.abstained,
    )


def encode_sse(event: ChatEvent) -> str:
    return f"event: {event.event}\ndata: {event.model_dump_json(exclude={'event'})}\n\n"
