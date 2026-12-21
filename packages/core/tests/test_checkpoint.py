import uuid

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from langchain_core.messages import AIMessage, HumanMessage
from pydantic import PostgresDsn
from sales_core.agent.runner import Agent, TurnOutcome, TurnRequest
from sales_core.agent.tools import AgentTools
from sales_core.checkpoint import CHECKPOINT_SCHEMA, open_checkpointer
from sales_core.db.models import Base
from sales_core.retrieval.search import Retriever
from sales_core.settings import Settings
from sales_core.testing import ScoresByContent, ScriptedChatModel, VectorsByText, direction
from sqlalchemy import Engine, text


def _settings(engine: Engine) -> Settings:
    url = engine.url.render_as_string(hide_password=False)
    return Settings(_env_file=None, database_url=PostgresDsn(url))


async def _ask(engine: Engine, model: ScriptedChatModel, thread_id: str, message: str) -> None:
    settings = _settings(engine)
    retriever = Retriever(engine, VectorsByText({}, default=direction(1.0)), ScoresByContent({}))
    async with open_checkpointer(settings) as checkpointer:
        agent = Agent.build(
            settings=settings,
            engine=engine,
            model=model,
            tools=AgentTools(engine, retriever),
            checkpointer=checkpointer,
            tracing=None,
        )
        events = [
            event
            async for event in agent.astream(TurnRequest(uuid.uuid4(), thread_id, "user", message))
        ]
    assert isinstance(events[-1], TurnOutcome)


def _public_tables(engine: Engine) -> set[str]:
    with engine.connect() as connection:
        return set(
            connection.execute(
                text(
                    "select table_name from information_schema.tables where table_schema = 'public'"
                )
            ).scalars()
        )


@pytest.mark.anyio
async def test_conversation_survives_reopening_the_checkpointer(clean_database: Engine) -> None:
    thread_id = str(uuid.uuid4())
    model = ScriptedChatModel(replies=[AIMessage("耳機保固 12 個月。"), AIMessage("筆電兩年。")])

    await _ask(clean_database, model, thread_id, "耳機保固多久？")
    await _ask(clean_database, model, thread_id, "那筆電呢？")

    remembered = [m.content for m in model.prompts[1] if isinstance(m, HumanMessage | AIMessage)]
    assert remembered == ["耳機保固多久？", "耳機保固 12 個月。", "那筆電呢？"]


@pytest.mark.anyio
async def test_checkpointer_tables_stay_out_of_the_migrated_schema(
    clean_database: Engine,
) -> None:
    before = _public_tables(clean_database)

    await _ask(clean_database, ScriptedChatModel(replies=[AIMessage("您好。")]), "thread", "嗨")

    with clean_database.connect() as connection:
        checkpoint_tables = connection.execute(
            text("select count(*) from information_schema.tables where table_schema = :schema"),
            {"schema": CHECKPOINT_SCHEMA},
        ).scalar_one()
        drift = compare_metadata(MigrationContext.configure(connection), Base.metadata)
    assert checkpoint_tables >= 3
    assert _public_tables(clean_database) == before
    assert drift == []
