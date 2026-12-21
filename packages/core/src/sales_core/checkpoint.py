from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg import AsyncConnection, sql
from psycopg.rows import DictRow, dict_row
from psycopg_pool import AsyncConnectionPool

from sales_core.settings import Settings

CHECKPOINT_SCHEMA = "langgraph"


def _conninfo(settings: Settings) -> str:
    return str(settings.database_url).replace("postgresql+psycopg://", "postgresql://", 1)


@asynccontextmanager
async def open_checkpointer(settings: Settings) -> AsyncIterator[AsyncPostgresSaver]:
    conninfo = _conninfo(settings)
    async with await AsyncConnection.connect(conninfo, autocommit=True) as connection:
        await connection.execute(
            sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(CHECKPOINT_SCHEMA))
        )
    async with AsyncConnectionPool[AsyncConnection[DictRow]](
        conninfo,
        max_size=10,
        open=False,
        kwargs={
            "autocommit": True,
            "prepare_threshold": 0,
            "row_factory": dict_row,
            "options": f"-c search_path={CHECKPOINT_SCHEMA}",
        },
    ) as pool:
        saver = AsyncPostgresSaver(pool)
        await saver.setup()
        yield saver
