import uuid
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints

Message = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
ClientId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
Comment = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: Message
    thread_id: uuid.UUID | None = None
    client_id: ClientId | None = None


class FeedbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: uuid.UUID
    score: Literal[0, 1]
    comment: Comment | None = None


class EscalateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: uuid.UUID


class Health(BaseModel):
    status: str
    app_version: str
