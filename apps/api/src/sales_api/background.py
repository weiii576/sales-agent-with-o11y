import asyncio
import logging
from collections.abc import Callable

logger = logging.getLogger(__name__)


class BackgroundJobs:
    def __init__(self) -> None:
        self._tasks: set[asyncio.Task[None]] = set()

    def spawn(self, name: str, job: Callable[[], None]) -> None:
        task = asyncio.create_task(self._run(name, job))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def drain(self) -> None:
        await asyncio.gather(*self._tasks)

    @staticmethod
    async def _run(name: str, job: Callable[[], None]) -> None:
        try:
            await asyncio.to_thread(job)
        except Exception:
            logger.exception("background job %s failed", name)
