"""The log of every state change. Rows are only ever added."""

from psycopg_pool import AsyncConnectionPool

from contracts.models import Snapshot, StateChange

_SCHEMA = """
create schema if not exists orchestrator;
create table if not exists orchestrator.state_changes (
    seq         bigint generated always as identity primary key,
    event_id    uuid not null unique,
    jira_key    text not null,
    allowed     boolean not null,
    occurred_at timestamptz not null,
    change      jsonb not null
);
create index if not exists state_changes_item on orchestrator.state_changes (jira_key, seq desc);
create or replace function orchestrator.refuse_change() returns trigger language plpgsql as
$$ begin raise exception 'the log can only be added to'; end $$;
create or replace trigger only_add before update or delete or truncate
    on orchestrator.state_changes for each statement execute function orchestrator.refuse_change();
"""


def _snapshot(change: StateChange) -> Snapshot:
    return Snapshot(state=change.to_state, resume_stack=change.resume_stack)


class MemoryEventStore:
    def __init__(self) -> None:
        self.changes: list[StateChange] = []

    async def append(self, change: StateChange) -> None:
        if all(old.event_id != change.event_id for old in self.changes):
            self.changes.append(change)

    async def latest(self, key: str) -> Snapshot | None:
        own = [c for c in await self.history(key) if c.decision.allowed]
        return _snapshot(own[-1]) if own else None

    async def history(self, key: str) -> list[StateChange]:
        return [c for c in self.changes if c.item.jira_key == key and not c.item.task]

    async def tasks(self, key: str) -> dict[int, Snapshot]:
        own = [c for c in self.changes if c.item.jira_key == key and c.decision.allowed]
        return {c.item.task: _snapshot(c) for c in own if c.item.task}


class PostgresEventStore:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def prepare(self) -> None:
        async with self._pool.connection() as db:
            await db.execute("select pg_advisory_xact_lock(hashtext('orchestrator.schema'))")
            await db.execute(_SCHEMA)

    async def append(self, change: StateChange) -> None:
        async with self._pool.connection() as db:
            await db.execute(
                "insert into orchestrator.state_changes"
                " (event_id, jira_key, allowed, occurred_at, change)"
                " values (%s, %s, %s, %s, %s::jsonb) on conflict (event_id) do nothing",
                (
                    change.event_id,
                    change.item.jira_key,
                    change.decision.allowed,
                    change.occurred_at,
                    change.model_dump_json(),
                ),
            )

    async def latest(self, key: str) -> Snapshot | None:
        async with self._pool.connection() as db:
            found = await db.execute(
                "select change::text from orchestrator.state_changes"
                " where jira_key = %s and allowed and change->'item'->>'task' is null"
                " order by seq desc limit 1",
                (key,),
            )
            row = await found.fetchone()
            return _snapshot(StateChange.model_validate_json(row[0])) if row else None

    async def history(self, key: str) -> list[StateChange]:
        async with self._pool.connection() as db:
            rows = await db.execute(
                "select change::text from orchestrator.state_changes where jira_key = %s"
                " and change->'item'->>'task' is null order by seq",
                (key,),
            )
            return [StateChange.model_validate_json(row[0]) for row in await rows.fetchall()]

    async def tasks(self, key: str) -> dict[int, Snapshot]:
        """The latest state of each task of a story."""
        async with self._pool.connection() as db:
            rows = await db.execute(
                "select distinct on (change->'item'->'task') change::text"
                " from orchestrator.state_changes"
                " where jira_key = %s and allowed and change->'item'->>'task' is not null"
                " order by change->'item'->'task', seq desc",
                (key,),
            )
            found = [StateChange.model_validate_json(row[0]) for row in await rows.fetchall()]
        return {c.item.task: _snapshot(c) for c in found if c.item.task}
