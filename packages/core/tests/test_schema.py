import json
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
        job_tables = connection.execute(
            text(
                "select count(*) from information_schema.tables "
                "where table_schema = 'procrastinate'"
            )
        ).scalar_one()
    assert tables == 13
    assert index_state_rows == 1
    assert job_tables == 4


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


def test_migration_to_reviews_keeps_the_cases_and_flags_a_database_already_holds(
    alembic_config: Config, engine: Engine
) -> None:
    by_person, by_simulator, flagged, held = (uuid.uuid4() for _ in range(4))
    reviewed_at = datetime(2026, 12, 23, 9, 0, tzinfo=UTC)
    command.downgrade(alembic_config, "0005")
    try:
        with engine.begin() as connection:
            for run_id, failure_type, simulated in (
                (by_person, "A", False),
                (by_simulator, "D", True),
            ):
                connection.execute(
                    text(
                        "insert into review_cases (run_id, failure_type, correction, trace_url, "
                        "reviewed_at, simulated_review) values (:run_id, :failure_type, "
                        ":correction, 'https://langsmith.test/trace', :reviewed_at, :simulated)"
                    ),
                    {
                        "run_id": run_id,
                        "failure_type": failure_type,
                        "correction": None if simulated else "可以貨到付款。",
                        "reviewed_at": reviewed_at,
                        "simulated": simulated,
                    },
                )
            for run_id in (flagged, held):
                connection.execute(
                    text(
                        "insert into turns (run_id, thread_id, message, outcome) values "
                        "(:run_id, 'thread', '可以貨到付款嗎', cast(:outcome as jsonb))"
                    ),
                    {"run_id": run_id, "outcome": json.dumps({"abstained": run_id == flagged})},
                )
            connection.execute(
                text("insert into review_requests (run_id) values (:run_id)"), {"run_id": flagged}
            )
            for judge, passed in (("context_sufficiency", True), ("groundedness", False)):
                connection.execute(
                    text(
                        "insert into judge_verdicts (run_id, judge, passed, reason, judge_model, "
                        "prompt_version) values (:run_id, :judge, :passed, '評審的理由', 'm', 'v')"
                    ),
                    {"run_id": flagged, "judge": judge, "passed": passed},
                )
            connection.execute(
                text(
                    "insert into held_judge_tasks (run_id, task) values "
                    "(:run_id, cast(:task as jsonb))"
                ),
                {
                    "run_id": held,
                    "task": json.dumps(
                        {
                            "run_id": str(held),
                            "flagged": False,
                            "turn": {"question": "q", "answer": "a", "tool_outputs": []},
                        }
                    ),
                },
            )

        command.upgrade(alembic_config, "head")

        with engine.connect() as connection:
            reviews = connection.execute(
                text(
                    "select c.run_id, r.source::text, r.is_wrong, r.failure_type::text, "
                    "r.correction, r.reviewed_at, r.reviewed_by from review_cases c "
                    "join reviews r on r.id = c.review_id order by r.source"
                )
            ).all()
            triggers = connection.execute(
                text("select run_id, kind::text, reason from review_triggers order by kind")
            ).all()
            evidence = connection.execute(
                text("select evidence from turns where run_id = :run_id"), {"run_id": held}
            ).scalar_one()
        assert [tuple(row) for row in reviews] == [
            (by_person, "langsmith", True, "A", "可以貨到付款。", reviewed_at, None),
            (by_simulator, "simulator", True, "D", None, reviewed_at, None),
        ]
        assert [tuple(row) for row in triggers] == [
            (flagged, "abstained", None),
            (flagged, "ungrounded", "評審的理由"),
        ]
        assert evidence == {"question": "q", "answer": "a", "tool_outputs": []}
    finally:
        command.upgrade(alembic_config, "head")
        with engine.begin() as connection:
            connection.execute(
                text(
                    "truncate turns, judge_verdicts, held_judge_tasks, review_requests, "
                    "review_cases, reviews, review_triggers cascade"
                )
            )
