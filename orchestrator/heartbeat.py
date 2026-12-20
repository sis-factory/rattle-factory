import asyncio
import contextlib
from collections.abc import Awaitable

from temporalio import activity


async def with_heartbeat[T](work: Awaitable[T]) -> T:
    """Lets Temporal notice a dead worker quickly, and stop an agent that isn't needed."""

    async def beat() -> None:
        while True:
            activity.heartbeat()
            await asyncio.sleep(5)

    beating = asyncio.create_task(beat())
    try:
        return await work
    finally:
        beating.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await beating
