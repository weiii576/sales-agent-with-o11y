from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import Connection, Engine, delete, select, text, update
from sqlalchemy.dialects.postgresql import insert

from sales_core.db.models import Chunk, IndexState, QaEntry, QaStatus
from sales_core.index.chunks import PlannedChunk, kb_drafts, plan_chunks, qa_drafts
from sales_core.index.embeddings import Embedder

_SYNC_LOCK_KEY = 7_301_001
_MAX_PLAN_ATTEMPTS = 3


@dataclass(frozen=True)
class SyncResult:
    added: int
    removed: int
    kept: int
    index_version: int

    @property
    def changed(self) -> bool:
        return self.added > 0 or self.removed > 0


class ConcurrentSyncError(RuntimeError):
    pass


def desired_chunks(
    connection: Connection, kb_dir: Path, embedding_model: str
) -> list[PlannedChunk]:
    approved = connection.execute(
        select(QaEntry).where(QaEntry.status == QaStatus.APPROVED).order_by(QaEntry.id)
    ).all()
    drafts = kb_drafts(kb_dir)
    for row in approved:
        drafts.extend(qa_drafts(QaEntry(**row._mapping)))
    return plan_chunks(drafts, embedding_model)


def _existing_ordinals(
    connection: Connection, only_doc_ids: Collection[str] | None
) -> dict[str, int]:
    statement = select(Chunk.chunk_id, Chunk.ordinal)
    if only_doc_ids is not None:
        statement = statement.where(Chunk.doc_id.in_(only_doc_ids))
    return {chunk_id: ordinal for chunk_id, ordinal in connection.execute(statement)}


def sync_index(
    engine: Engine,
    embedder: Embedder,
    kb_dir: Path,
    *,
    source_version: str,
    only_doc_ids: Collection[str] | None = None,
) -> SyncResult:
    embeddings: dict[str, list[float]] = {}
    for _ in range(_MAX_PLAN_ATTEMPTS):
        with engine.connect() as connection:
            desired = _in_scope(desired_chunks(connection, kb_dir, embedder.model), only_doc_ids)
            existing = _existing_ordinals(connection, only_doc_ids)
        to_embed = [
            chunk
            for chunk in desired
            if chunk.chunk_id not in existing and chunk.chunk_id not in embeddings
        ]
        if to_embed:
            vectors = embedder.embed([chunk.draft.embedded_text for chunk in to_embed])
            embeddings.update(zip((chunk.chunk_id for chunk in to_embed), vectors, strict=True))

        with engine.begin() as connection:
            connection.execute(text("select pg_advisory_xact_lock(:key)"), {"key": _SYNC_LOCK_KEY})
            current = _in_scope(desired_chunks(connection, kb_dir, embedder.model), only_doc_ids)
            existing = _existing_ordinals(connection, only_doc_ids)
            missing = [chunk for chunk in current if chunk.chunk_id not in existing]
            if any(chunk.chunk_id not in embeddings for chunk in missing):
                continue
            return _apply(connection, current, existing, missing, embeddings, source_version)
    raise ConcurrentSyncError(
        f"the index kept changing underneath the sync for {_MAX_PLAN_ATTEMPTS} attempts"
    )


def _in_scope(
    chunks: list[PlannedChunk], only_doc_ids: Collection[str] | None
) -> list[PlannedChunk]:
    if only_doc_ids is None:
        return chunks
    return [chunk for chunk in chunks if chunk.draft.doc_id in only_doc_ids]


def _apply(
    connection: Connection,
    desired: list[PlannedChunk],
    existing: dict[str, int],
    missing: list[PlannedChunk],
    embeddings: dict[str, list[float]],
    source_version: str,
) -> SyncResult:
    desired_ids = {chunk.chunk_id for chunk in desired}
    stale_ids = [chunk_id for chunk_id in existing if chunk_id not in desired_ids]
    if stale_ids:
        connection.execute(delete(Chunk).where(Chunk.chunk_id.in_(stale_ids)))
    if missing:
        connection.execute(
            insert(Chunk),
            [
                {
                    "chunk_id": chunk.chunk_id,
                    "doc_id": chunk.draft.doc_id,
                    "source_type": chunk.draft.source_type,
                    "tenant_id": chunk.draft.tenant_id,
                    "ordinal": chunk.ordinal,
                    "embedded_text": chunk.draft.embedded_text,
                    "content": chunk.draft.content,
                    "embedding": embeddings[chunk.chunk_id],
                    "content_hash": chunk.content_hash,
                    "source_version": source_version,
                }
                for chunk in missing
            ],
        )
    for chunk in desired:
        if chunk.chunk_id in existing and existing[chunk.chunk_id] != chunk.ordinal:
            connection.execute(
                update(Chunk).where(Chunk.chunk_id == chunk.chunk_id).values(ordinal=chunk.ordinal)
            )

    changed = bool(stale_ids or missing)
    if changed:
        connection.execute(
            update(IndexState).values(
                index_version=IndexState.index_version + 1, source_version=source_version
            )
        )
    index_version = connection.execute(select(IndexState.index_version)).scalar_one()
    return SyncResult(
        added=len(missing),
        removed=len(stale_ids),
        kept=len(desired) - len(missing),
        index_version=index_version,
    )
