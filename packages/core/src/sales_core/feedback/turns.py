import uuid
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict
from sqlalchemy import Engine, select, update
from sqlalchemy.dialects.postgresql import insert

from sales_core.agent.outcome import Passage, ToolOutput, TurnOutcome
from sales_core.agent.text import mask_contact_details
from sales_core.db.models import Turn
from sales_core.index.embeddings import Embedder

EARLIER_MESSAGES_KEPT = 3


class SourceRef(BaseModel):
    model_config = ConfigDict(frozen=True)

    chunk_id: str
    doc_id: str


class TurnRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    answer: str
    abstained: bool
    cited: tuple[SourceRef, ...]
    retrieved: tuple[SourceRef, ...]

    @property
    def source_doc_ids(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(ref.doc_id for ref in (*self.cited, *self.retrieved)))


@dataclass(frozen=True)
class ReviewedTurn:
    message: str
    earlier_messages: tuple[str, ...]
    record: TurnRecord | None


def turn_record(outcome: TurnOutcome) -> TurnRecord:
    return TurnRecord(
        answer=mask_contact_details(outcome.answer),
        abstained=outcome.abstained,
        cited=tuple(
            SourceRef(chunk_id=citation.chunk_id, doc_id=citation.doc_id)
            for citation in outcome.citations
        ),
        retrieved=tuple(
            SourceRef(chunk_id=passage.chunk_id, doc_id=passage.doc_id)
            for record in outcome.searches
            for passage in record.passages
        ),
    )


class TurnEvidence(BaseModel):
    model_config = ConfigDict(frozen=True)

    tool_outputs: tuple[ToolOutput, ...]
    earlier_questions: tuple[str, ...] = ()
    earlier_tool_outputs: tuple[ToolOutput, ...] = ()
    passages: tuple[Passage, ...] = ()


def _masked(outputs: tuple[ToolOutput, ...]) -> tuple[ToolOutput, ...]:
    return tuple(
        ToolOutput(
            tool=output.tool,
            arguments=mask_contact_details(output.arguments),
            content=mask_contact_details(output.content),
        )
        for output in outputs
    )


def turn_evidence(outcome: TurnOutcome) -> TurnEvidence:
    return TurnEvidence(
        tool_outputs=_masked(outcome.tool_outputs),
        earlier_questions=tuple(mask_contact_details(text) for text in outcome.earlier_questions),
        earlier_tool_outputs=_masked(outcome.earlier_tool_outputs),
        passages=tuple(passage for record in outcome.searches for passage in record.passages),
    )


def reviewed_turn(engine: Engine, run_id: uuid.UUID) -> ReviewedTurn | None:
    with engine.connect() as connection:
        turn = connection.execute(
            select(Turn.thread_id, Turn.message, Turn.outcome, Turn.created_at).where(
                Turn.run_id == run_id
            )
        ).first()
        if turn is None:
            return None
        earlier = connection.execute(
            select(Turn.message)
            .where(Turn.thread_id == turn.thread_id, Turn.created_at < turn.created_at)
            .order_by(Turn.created_at.desc())
            .limit(EARLIER_MESSAGES_KEPT)
        ).scalars()
        earlier_messages = tuple(
            mask_contact_details(message) for message in reversed(list(earlier))
        )
    return ReviewedTurn(
        message=mask_contact_details(turn.message),
        earlier_messages=earlier_messages,
        record=None if turn.outcome is None else TurnRecord.model_validate(turn.outcome),
    )


class TurnLog:
    def __init__(self, engine: Engine, embedder: Embedder, rephrase_threshold: float) -> None:
        self._engine = engine
        self._embedder = embedder
        self._rephrase_threshold = rephrase_threshold

    def open(self, run_id: uuid.UUID, thread_id: str, message: str) -> None:
        statement = insert(Turn).values(run_id=run_id, thread_id=thread_id, message=message)
        with self._engine.begin() as connection:
            connection.execute(statement.on_conflict_do_nothing(index_elements=[Turn.run_id]))

    def close(self, run_id: uuid.UUID, outcome: TurnOutcome) -> None:
        record = turn_record(outcome).model_dump(mode="json")
        evidence = turn_evidence(outcome).model_dump(mode="json")
        with self._engine.begin() as connection:
            connection.execute(
                update(Turn).where(Turn.run_id == run_id).values(outcome=record, evidence=evidence)
            )

    def exists(self, run_id: uuid.UUID) -> bool:
        with self._engine.connect() as connection:
            found = connection.execute(select(Turn.run_id).where(Turn.run_id == run_id)).first()
        return found is not None

    def rephrased_turn(self, run_id: uuid.UUID) -> uuid.UUID | None:
        with self._engine.connect() as connection:
            turn = connection.execute(
                select(Turn.thread_id, Turn.message, Turn.created_at).where(Turn.run_id == run_id)
            ).one()
        embedding = self._embedder.embed([turn.message])[0]
        similarity = (1 - Turn.embedding.cosine_distance(embedding)).label("similarity")
        with self._engine.begin() as connection:
            connection.execute(
                update(Turn).where(Turn.run_id == run_id).values(embedding=embedding)
            )
            previous = connection.execute(
                select(Turn.run_id, similarity)
                .where(Turn.thread_id == turn.thread_id, Turn.created_at < turn.created_at)
                .order_by(Turn.created_at.desc())
                .limit(1)
            ).first()
        if previous is None or previous.similarity is None:
            return None
        return previous.run_id if previous.similarity >= self._rephrase_threshold else None
