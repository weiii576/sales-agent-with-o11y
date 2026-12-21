import uuid
from datetime import UTC, datetime

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sales_core.db.models import EMBEDDING_DIMENSIONS, Base, Chunk, QaEntry, QaStatus, SourceType
from sqlalchemy import Connection, Engine, insert, select, text
from sqlalchemy.exc import IntegrityError


def _chunk(chunk_id: str, embedded_text: str, hot_dimension: int) -> dict[str, object]:
    embedding = [0.0] * EMBEDDING_DIMENSIONS
    embedding[hot_dimension] = 1.0
    return {
        "chunk_id": chunk_id,
        "doc_id": f"kb/{chunk_id}.md",
        "source_type": SourceType.DOC,
        "ordinal": 0,
        "embedded_text": embedded_text,
        "content": embedded_text,
        "embedding": embedding,
        "content_hash": chunk_id,
        "source_version": "test",
    }


def test_models_match_the_migrated_schema(connection: Connection) -> None:
    differences = compare_metadata(MigrationContext.configure(connection), Base.metadata)

    assert differences == []


def test_migrations_can_be_rolled_back_and_reapplied(
    alembic_config: Config, engine: Engine
) -> None:
    command.downgrade(alembic_config, "base")
    command.upgrade(alembic_config, "head")

    with engine.connect() as connection:
        tables = connection.execute(
            text("select count(*) from information_schema.tables where table_schema = 'public'")
        ).scalar_one()
        index_state_rows = connection.execute(text("select count(*) from index_state")).scalar_one()
    assert tables == 5
    assert index_state_rows == 1


def test_approved_qa_entry_requires_an_approver(connection: Connection) -> None:
    with pytest.raises(IntegrityError, match="ck_qa_entries_approved_has_approver"):
        connection.execute(
            insert(QaEntry).values(
                id=uuid.uuid4(),
                question_variants=["可以貨到付款嗎？"],
                answer="可以。",
                status=QaStatus.APPROVED,
                created_by="bridge",
            )
        )


def test_approved_qa_entry_with_approver_is_accepted(connection: Connection) -> None:
    entry_id = uuid.uuid4()

    connection.execute(
        insert(QaEntry).values(
            id=entry_id,
            question_variants=["可以貨到付款嗎？"],
            answer="可以。",
            status=QaStatus.APPROVED,
            created_by="bridge",
            approved_by="reviewer",
            approved_at=datetime.now(UTC),
        )
    )

    stored = connection.execute(select(QaEntry.status).where(QaEntry.id == entry_id)).scalar_one()
    assert stored is QaStatus.APPROVED


def test_qa_entry_without_a_question_is_rejected(connection: Connection) -> None:
    with pytest.raises(IntegrityError, match="ck_qa_entries_has_question"):
        connection.execute(
            insert(QaEntry).values(
                id=uuid.uuid4(), question_variants=[], answer="可以。", created_by="bridge"
            )
        )


def test_index_state_cannot_hold_a_second_row(connection: Connection) -> None:
    with pytest.raises(IntegrityError):
        connection.execute(text("insert into index_state (id) values (false)"))


def test_nearest_chunk_by_cosine_distance_comes_first(connection: Connection) -> None:
    connection.execute(insert(Chunk), [_chunk("near", "甲", 0), _chunk("far", "乙", 1)])
    query = [0.0] * EMBEDDING_DIMENSIONS
    query[0] = 1.0

    ordered = connection.execute(
        select(Chunk.chunk_id).order_by(Chunk.embedding.cosine_distance(query))
    ).scalars()

    assert list(ordered) == ["near", "far"]


def test_two_character_chinese_word_is_found_by_bigram_search(connection: Connection) -> None:
    connection.execute(
        insert(Chunk),
        [
            _chunk("warranty", "耳機類產品保固一年，自發票日起算。", 0),
            _chunk("shipping", "單筆訂單滿額免運費。", 1),
        ],
    )

    found = connection.execute(
        select(Chunk.chunk_id).where(Chunk.embedded_text.like(text("likequery('保固')")))
    ).scalars()

    assert list(found) == ["warranty"]
