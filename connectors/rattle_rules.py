"""Asks the Rattle program, which runs as a child of this process. It has no network address,
so nothing else can ask it or answer in its place."""

import asyncio
import contextlib
import logging
from asyncio.subprocess import PIPE, Process
from collections.abc import Sequence

from contracts.models import AccessFacts, Reason
from contracts.states import Event, State
from decisions.two_checks import ANSWERS, question

log = logging.getLogger(__name__)


class RattleRules:
    def __init__(self, program: Sequence[str], seconds: float = 5) -> None:
        self._program, self._seconds = program, seconds
        self._lock = asyncio.Lock()
        self._running: Process | None = None

    async def decide(
        self, facts: AccessFacts, state: State, event: Event | None, *, direct: bool
    ) -> Reason | None:
        """``None`` if there is no answer that can be trusted, also from a fresh program."""
        asked = question(facts, state, event, direct=direct)
        async with self._lock:
            for _ in range(2):
                try:
                    async with asyncio.timeout(self._seconds):
                        return await self._ask(asked)
                except (OSError, TimeoutError, ValueError) as error:
                    log.error("the Rattle rules gave no answer: %r", error)
                    await self._stop()
                except BaseException:  # stopped halfway, so its answer would come too late
                    await self._stop()
                    raise
        return None

    async def _ask(self, asked: str) -> Reason:
        if self._running is None:
            self._running = await asyncio.create_subprocess_exec(
                *self._program, stdin=PIPE, stdout=PIPE, env={}
            )
        to, back = self._running.stdin, self._running.stdout
        if to is None or back is None:
            raise ValueError("no connection")
        to.write(f"{asked}\n".encode())
        await to.drain()
        told = (await back.readline()).decode("ascii")
        # The question comes back with the answer, so an answer to another one can't be used.
        for answer, reason in ANSWERS.items():
            if told == f"{asked}={answer}\n":
                return reason
        raise ValueError(f"not an answer to {asked}: {told[:80]!r}")

    async def _stop(self) -> None:
        running, self._running = self._running, None
        if running:
            with contextlib.suppress(ProcessLookupError):
                running.kill()
            await asyncio.shield(running.wait())

    async def close(self) -> None:
        async with self._lock:
            await self._stop()
