import codecs
import json
import uuid
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, Field, TypeAdapter, ValidationError


@dataclass(frozen=True)
class SseMessage:
    event: str
    data: str


class SseDecoder:
    def __init__(self) -> None:
        self._utf8 = codecs.getincrementaldecoder("utf-8")()
        self._rest = ""

    def feed(self, chunk: bytes) -> list[SseMessage]:
        text = self._rest + self._utf8.decode(chunk)
        held_back = "\r" if text.endswith("\r") else ""
        normalized = text[: len(text) - len(held_back)].replace("\r\n", "\n").replace("\r", "\n")
        *blocks, unfinished = normalized.split("\n\n")
        self._rest = unfinished + held_back
        return [message for block in blocks for message in _messages(block)]


def _messages(block: str) -> list[SseMessage]:
    event = "message"
    data: list[str] = []
    for line in block.split("\n"):
        if not line or line.startswith(":"):
            continue
        field, _, raw_value = line.partition(":")
        value = raw_value.removeprefix(" ")
        if field == "event":
            event = value
        if field == "data":
            data.append(value)
    return [SseMessage(event, "\n".join(data))] if data else []


class Started(BaseModel):
    event: Literal["started"]
    run_id: uuid.UUID
    thread_id: uuid.UUID


class Token(BaseModel):
    event: Literal["token"]
    text: str


class Tool(BaseModel):
    event: Literal["tool"]
    name: Literal["search_knowledge", "lookup_product", "create_lead"]


class Citation(BaseModel):
    marker: str = Field(min_length=1)
    doc_id: str = Field(min_length=1)
    title: str


class Final(BaseModel):
    event: Literal["final"]
    answer: str
    citations: list[Citation]
    abstained: bool


class Error(BaseModel):
    event: Literal["error"]
    message: str


type ChatEvent = Started | Token | Tool | Final | Error

_CHAT_EVENT: TypeAdapter[ChatEvent] = TypeAdapter(
    Annotated[Started | Token | Tool | Final | Error, Field(discriminator="event")]
)


class ChatProtocolError(RuntimeError):
    pass


def parse_chat_event(message: SseMessage) -> ChatEvent:
    try:
        data = json.loads(message.data)
    except json.JSONDecodeError as error:
        raise ChatProtocolError(f"the data of a {message.event} event is not JSON") from error
    if not isinstance(data, dict):
        raise ChatProtocolError(f"the data of a {message.event} event is not an object")
    try:
        return _CHAT_EVENT.validate_python({**data, "event": message.event})
    except ValidationError as error:
        raise ChatProtocolError(
            f"a {message.event} event does not match the chat contract: {error.error_count()} "
            "problem(s)"
        ) from error
