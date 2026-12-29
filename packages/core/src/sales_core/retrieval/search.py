from dataclasses import dataclass, replace

from sqlalchemy import Engine, or_, select

from sales_core.db.models import Chunk, SourceType
from sales_core.index.embeddings import Embedder
from sales_core.retrieval.rerank import Reranker


@dataclass(frozen=True)
class RetrievalConfig:
    use_reranker: bool = True
    candidate_count: int = 30
    result_count: int = 5
    answer_priority_threshold: float = 0.8
    answer_priority_margin: float = 0.1


@dataclass(frozen=True)
class RetrievedChunk:
    chunk_id: str
    doc_id: str
    source_type: SourceType
    content: str
    score: float


@dataclass(frozen=True)
class RetrievalResult:
    query: str
    chunks: list[RetrievedChunk]
    candidate_doc_ids: list[str]

    @property
    def top_score(self) -> float:
        return max((chunk.score for chunk in self.chunks), default=0.0)

    @property
    def doc_ids(self) -> list[str]:
        return list(dict.fromkeys(chunk.doc_id for chunk in self.chunks))


def _best_per_passage(chunks: list[RetrievedChunk]) -> list[RetrievedChunk]:
    best: dict[tuple[str, str], RetrievedChunk] = {}
    for chunk in chunks:
        key = (chunk.doc_id, chunk.content)
        if key not in best or chunk.score > best[key].score:
            best[key] = chunk
    return list(best.values())


def _order(
    chunks: list[RetrievedChunk], answer_priority_threshold: float, answer_priority_margin: float
) -> list[RetrievedChunk]:
    best_document_score = max(
        (chunk.score for chunk in chunks if chunk.source_type is SourceType.DOC), default=0.0
    )
    lowest_trusted_score = max(
        answer_priority_threshold, best_document_score - answer_priority_margin
    )

    def is_trusted_answer(chunk: RetrievedChunk) -> bool:
        return chunk.source_type is SourceType.QA and chunk.score >= lowest_trusted_score

    return sorted(chunks, key=lambda chunk: (not is_trusted_answer(chunk), -chunk.score))


def rank(chunks: list[RetrievedChunk], config: RetrievalConfig) -> list[RetrievedChunk]:
    ordered = _order(
        _best_per_passage(chunks), config.answer_priority_threshold, config.answer_priority_margin
    )
    return ordered[: config.result_count]


class Retriever:
    def __init__(
        self,
        engine: Engine,
        embedder: Embedder,
        reranker: Reranker,
        config: RetrievalConfig | None = None,
    ) -> None:
        self._engine = engine
        self._embedder = embedder
        self._reranker = reranker
        self._config = config or RetrievalConfig()

    @property
    def config(self) -> RetrievalConfig:
        return self._config

    def search(
        self, query: str, tenant_id: str | None = None, result_count: int | None = None
    ) -> RetrievalResult:
        config = self._config
        embedding = self._embedder.embed([query])[0]
        distance = Chunk.embedding.cosine_distance(embedding)
        statement = (
            select(
                Chunk.chunk_id,
                Chunk.doc_id,
                Chunk.source_type,
                Chunk.content,
                (1 - distance).label("similarity"),
            )
            .where(or_(Chunk.tenant_id.is_(None), Chunk.tenant_id == tenant_id))
            .order_by(distance, Chunk.chunk_id)
            .limit(config.candidate_count)
        )
        with self._engine.connect() as connection:
            rows = connection.execute(statement).all()
        candidates = [
            RetrievedChunk(
                chunk_id=row.chunk_id,
                doc_id=row.doc_id,
                source_type=row.source_type,
                content=row.content,
                score=float(row.similarity),
            )
            for row in rows
        ]
        if config.use_reranker and candidates:
            scores = self._reranker.score(query, [chunk.content for chunk in candidates])
            candidates = [
                replace(chunk, score=score) for chunk, score in zip(candidates, scores, strict=True)
            ]
        return RetrievalResult(
            query=query,
            chunks=rank(
                candidates, replace(config, result_count=result_count or config.result_count)
            ),
            candidate_doc_ids=list(dict.fromkeys(chunk.doc_id for chunk in candidates)),
        )
