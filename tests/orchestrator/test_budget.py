import asyncio
from decimal import Decimal
from uuid import uuid4

import pytest
from psycopg_pool import AsyncConnectionPool

from contracts.models import Level, WorkRules
from contracts.ports import AgentFailed
from orchestrator.budget import PostgresSpending, TicketBudget
from tests.stand_ins import MemorySpending


async def check(store):
    def ticket():
        return TicketBudget(store, f"PAY-{uuid4().int % 10**9 + 1}", WorkRules())

    cheap = ticket()
    assert await cheap.left(Level.CHEAP) == 1 and await cheap.describe() == ""
    one = await cheap.hold(Level.CHEAP, Decimal("0.75"))
    with pytest.raises(AgentFailed, match=r"\$0.75 of \$1.00"):
        await cheap.hold(Level.CHEAP, Decimal("0.26"))
    await cheap.settle(one, Decimal("0.000123"))
    assert await cheap.left(Level.CHEAP) == Decimal("0.999877")
    # The high model raises the limit for the whole ticket; it isn't a second budget.
    await cheap.hold(Level.HIGH, Decimal("4.5"))
    with pytest.raises(AgentFailed, match=r"\$4.50 of \$5.00"):
        await cheap.hold(Level.CHEAP, Decimal("0.5"))

    busy = ticket()  # many at once never get more than there is
    tries = [busy.hold(Level.HIGH, Decimal("1.5")) for _ in range(8)]
    results = await asyncio.gather(*tries, return_exceptions=True)
    assert sum(isinstance(r, AgentFailed) for r in results) == 5
    assert await busy.left(Level.HIGH) == Decimal("0.5")


async def test_memory():
    await check(MemorySpending())


async def test_postgres(database_url):
    async with AsyncConnectionPool(database_url, open=False) as pool:
        store = PostgresSpending(pool)
        await store.prepare()
        await store.prepare()
        await check(store)
