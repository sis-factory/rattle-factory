"""Webhooks wait here until the workflow has them, so a Temporal outage loses nothing. It also notes
when the gateway was last able to save one, which shows afterwards that there was an outage."""

from datetime import datetime, timedelta

from psycopg_pool import AsyncConnectionPool

from contracts.models import Outage

# Jira repeats a failed webhook for some minutes, so a short break such as an update loses nothing.
LONGEST_BREAK = timedelta(seconds=60)
# New events wait this long for missed ones, so that they are handled in order. If Jira can't be
# read by then, they go on without.
WAIT_FOR_MISSED = timedelta(minutes=2)

_SCHEMA = """
create schema if not exists gateway;
create table if not exists gateway.inbox (
    seq         bigint generated always as identity primary key,
    delivery_id text not null unique,
    body        bytea not null,
    received_at timestamptz not null default now(),
    finished_at timestamptz,
    rejected    text,
    happened_at timestamptz not null default now()
);
create index if not exists inbox_open on gateway.inbox (seq) where finished_at is null;
create table if not exists gateway.alive (
    only_one boolean primary key default true check (only_one),
    at       timestamptz not null
);
create table if not exists gateway.outages (
    id          bigint generated always as identity primary key,
    since       timestamptz not null,
    noticed_at  timestamptz not null default now(),
    finished_at timestamptz
);
"""


class PostgresInbox:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def prepare(self) -> None:
        async with self._pool.connection() as db:
            await db.execute("select pg_advisory_xact_lock(hashtext('gateway.schema'))")
            await db.execute(_SCHEMA)

    async def put(self, delivery_id: str, body: bytes, happened_at: datetime | None = None) -> bool:
        async with self._pool.connection() as db:
            done = await db.execute(
                "insert into gateway.inbox (delivery_id, body, happened_at)"
                " values (%s, %s, coalesce(%s, now())) on conflict (delivery_id) do nothing",
                (delivery_id, body, happened_at),
            )
            return done.rowcount == 1

    async def pending(self, limit: int) -> list[tuple[str, bytes]]:
        async with self._pool.connection() as db:
            rows = await db.execute(
                "select delivery_id, body from gateway.inbox"
                " where finished_at is null order by happened_at, seq limit %s",
                (limit,),
            )
            return [(str(a), bytes(b)) for a, b in await rows.fetchall()]

    async def done(self, delivery_id: str) -> None:
        await self._finish(delivery_id, None)

    async def reject(self, delivery_id: str, why: str) -> None:
        await self._finish(delivery_id, why)

    async def _finish(self, delivery_id: str, why: str | None) -> None:
        async with self._pool.connection() as db:
            await db.execute(
                "update gateway.inbox set finished_at = now(), rejected = %s"
                " where delivery_id = %s",
                (why, delivery_id),
            )

    async def beat(self) -> None:
        async with self._pool.connection() as db:
            found = await db.execute("select at from gateway.alive for update")
            before = await found.fetchone()
            await db.execute(
                "insert into gateway.alive (at) values (now())"
                " on conflict (only_one) do update set at = excluded.at"
            )
            if before:
                await db.execute(
                    "insert into gateway.outages (since) select %s where now() - %s > %s",
                    (before[0], before[0], LONGEST_BREAK),
                )

    async def missed(self, time: timedelta) -> None:
        async with self._pool.connection() as db:
            await db.execute("insert into gateway.outages (since) values (now() - %s)", (time,))

    async def outages(self) -> list[Outage]:
        async with self._pool.connection() as db:
            rows = await db.execute(
                "select id, since from gateway.outages where finished_at is null order by id"
            )
            return [Outage(id=a, since=b) for a, b in await rows.fetchall()]

    async def caught_up(self, outage_id: int) -> None:
        async with self._pool.connection() as db:
            await db.execute(
                "update gateway.outages set finished_at = now() where id = %s", (outage_id,)
            )

    async def must_wait(self) -> bool:
        async with self._pool.connection() as db:
            found = await db.execute(
                "select 1 from gateway.outages where finished_at is null"
                " and now() - noticed_at < %s limit 1",
                (WAIT_FOR_MISSED,),
            )
            return await found.fetchone() is not None
