"""What each ticket has cost. The most a call can cost is put aside before the call, and replaced
by the real cost after it. If a worker dies in between, the larger amount stays counted."""

from decimal import Decimal
from uuid import UUID, uuid4

from psycopg_pool import AsyncConnectionPool

from contracts.models import Level, Spent, WorkRules
from contracts.ports import AgentFailed, Spending
from decisions.cost import limit_for

_SCHEMA = """
create schema if not exists orchestrator;
create table if not exists orchestrator.spending (
    id       uuid primary key,
    jira_key text not null,
    level    text not null,
    usd      numeric(14, 6) not null check (usd >= 0),
    at       timestamptz not null default now()
);
create index if not exists spending_by_ticket on orchestrator.spending (jira_key);
"""


class TicketBudget:
    """The budget of one ticket, as the agents see it."""

    def __init__(self, store: Spending, key: str, rules: WorkRules) -> None:
        self._store, self._key, self._rules = store, key, rules

    async def left(self, level: Level) -> Decimal:
        spent = await self._store.spent(self._key)
        return limit_for(self._rules, spent.levels | {level}) - spent.usd

    async def hold(self, level: Level, usd: Decimal) -> UUID:
        one = uuid4()
        if not await self._store.hold(one, self._key, level, usd, self._rules):
            raise await self.used_up(level)
        return one

    async def settle(self, one: UUID, usd: Decimal) -> None:
        await self._store.settle(one, usd)

    async def used_up(self, level: Level) -> AgentFailed:
        spent = await self._store.spent(self._key)
        limit = limit_for(self._rules, spent.levels | {level})
        return AgentFailed(
            f"The next step could go over this ticket's cost limit: ${spent.usd:.2f} of"
            f" ${limit:.2f} is used. An admin can raise the limit; then write @ai retry."
        )

    async def describe(self) -> str:
        spent = await self._store.spent(self._key)
        if not spent.usd:
            return ""
        return (
            f"Cost so far: ${spent.usd:.2f} of at most ${limit_for(self._rules, spent.levels):.2f}."
        )


class MemorySpending:
    """For tests."""

    def __init__(self) -> None:
        self.rows: dict[UUID, tuple[str, Level, Decimal]] = {}

    async def spent(self, key: str) -> Spent:
        mine = [(level, usd) for k, level, usd in self.rows.values() if k == key]
        return Spent(usd=sum((u for _, u in mine), Decimal()), levels=frozenset(x for x, _ in mine))

    async def hold(self, one: UUID, key: str, level: Level, usd: Decimal, rules: WorkRules) -> bool:
        before = await self.spent(key)
        if before.usd + usd > limit_for(rules, before.levels | {level}):
            return False
        self.rows[one] = (key, level, usd)
        return True

    async def settle(self, one: UUID, usd: Decimal) -> None:
        key, level, _ = self.rows[one]
        self.rows[one] = (key, level, usd)


class PostgresSpending:
    _SUM = (
        "select coalesce(sum(usd), 0), coalesce(array_agg(distinct level), '{}')"
        " from orchestrator.spending where jira_key = %s"
    )

    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def prepare(self) -> None:
        async with self._pool.connection() as db:
            await db.execute("select pg_advisory_xact_lock(hashtext('orchestrator.schema'))")
            await db.execute(_SCHEMA)

    async def spent(self, key: str) -> Spent:
        async with self._pool.connection() as db:
            row = await (await db.execute(self._SUM, (key,))).fetchone()
        return Spent(usd=row[0], levels=row[1]) if row else Spent()

    async def hold(self, one: UUID, key: str, level: Level, usd: Decimal, rules: WorkRules) -> bool:
        async with self._pool.connection() as db:
            # Two calls for one ticket must not both see the same money left.
            await db.execute("select pg_advisory_xact_lock(hashtext(%s))", (f"spending:{key}",))
            row = await (await db.execute(self._SUM, (key,))).fetchone()
            before = Spent(usd=row[0], levels=row[1]) if row else Spent()
            if before.usd + usd > limit_for(rules, before.levels | {level}):
                return False
            await db.execute(
                "insert into orchestrator.spending (id, jira_key, level, usd)"
                " values (%s, %s, %s, %s)",
                (one, key, level.value, usd),
            )
            return True

    async def settle(self, one: UUID, usd: Decimal) -> None:
        async with self._pool.connection() as db:
            await db.execute("update orchestrator.spending set usd = %s where id = %s", (usd, one))
