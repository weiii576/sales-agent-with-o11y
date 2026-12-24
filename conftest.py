from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine, create_engine, text
from testcontainers.community.postgres import PostgresContainer

REPO_ROOT = Path(__file__).resolve().parent


@pytest.fixture(scope="session")
def alembic_config() -> Iterator[Config]:
    with PostgresContainer("pgvector/pgvector:0.8.2-pg17", driver="psycopg") as postgres:
        config = Config(str(REPO_ROOT / "alembic.ini"))
        config.set_main_option("script_location", str(REPO_ROOT / "migrations"))
        config.set_main_option("sqlalchemy.url", postgres.get_connection_url())
        command.upgrade(config, "head")
        yield config


@pytest.fixture(scope="session")
def engine(alembic_config: Config) -> Iterator[Engine]:
    url = alembic_config.get_main_option("sqlalchemy.url")
    assert url is not None
    engine = create_engine(url)
    yield engine
    engine.dispose()


@pytest.fixture
def connection(engine: Engine) -> Iterator[Connection]:
    with engine.connect() as connection:
        transaction = connection.begin()
        yield connection
        transaction.rollback()


@pytest.fixture
def clean_index(engine: Engine) -> Iterator[Engine]:
    def reset() -> None:
        with engine.begin() as connection:
            connection.execute(text("truncate chunks, qa_entries"))
            connection.execute(
                text("update index_state set index_version = 0, source_version = null")
            )

    reset()
    yield engine
    reset()


@pytest.fixture(autouse=True)
def tracing_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    for variable in ("LANGSMITH_TRACING", "LANGSMITH_TRACING_V2", "LANGCHAIN_TRACING_V2"):
        monkeypatch.setenv(variable, "false")


@pytest.fixture
def clean_database(clean_index: Engine) -> Iterator[Engine]:
    def reset() -> None:
        with clean_index.begin() as connection:
            connection.execute(
                text(
                    "truncate products, leads, turns, judge_verdicts, held_judge_tasks, "
                    "review_requests, review_cases, reviews, review_triggers, "
                    "procrastinate.procrastinate_jobs cascade"
                )
            )

    reset()
    yield clean_index
    reset()


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"
