from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine, create_engine, text
from testcontainers.core.image import DockerImage
from testcontainers.postgres import PostgresContainer

REPO_ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="session")
def alembic_config() -> Iterator[Config]:
    image = DockerImage(path=str(REPO_ROOT / "docker" / "postgres"), tag="sales-agent-db:test")
    image.build()
    with PostgresContainer(str(image), driver="psycopg") as postgres:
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
