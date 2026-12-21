import uuid

from sqlalchemy import Engine, select, update
from sqlalchemy.dialects.postgresql import insert

from sales_core.db.models import Turn
from sales_core.index.embeddings import Embedder


class TurnLog:
    def __init__(self, engine: Engine, embedder: Embedder, rephrase_threshold: float) -> None:
        self._engine = engine
        self._embedder = embedder
        self._rephrase_threshold = rephrase_threshold

    def open(self, run_id: uuid.UUID, thread_id: str, message: str) -> None:
        statement = insert(Turn).values(run_id=run_id, thread_id=thread_id, message=message)
        with self._engine.begin() as connection:
            connection.execute(statement.on_conflict_do_nothing(index_elements=[Turn.run_id]))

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
