"""A ticket's working context, kept while no workflow is running for it."""

from psycopg_pool import AsyncConnectionPool

_SCHEMA = """
create schema if not exists orchestrator;
create table if not exists orchestrator.memory (
    jira_key text primary key,
    saved_at timestamptz not null default now(),
    memory   jsonb not null
);
"""


class InProcessMemory:
    def __init__(self) -> None:
        self.saved: dict[str, str] = {}

    async def save(self, key: str, text: str) -> None:
        self.saved[key] = text

    async def load(self, key: str) -> str | None:
        return self.saved.get(key)


class PostgresMemory:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def prepare(self) -> None:
        async with self._pool.connection() as db:
            await db.execute("select pg_advisory_xact_lock(hashtext('orchestrator.schema'))")
            await db.execute(_SCHEMA)

    async def save(self, key: str, text: str) -> None:
        async with self._pool.connection() as db:
            await db.execute(
                "insert into orchestrator.memory (jira_key, memory) values (%s, %s::jsonb)"
                " on conflict (jira_key) do update set memory = excluded.memory, saved_at = now()",
                (key, text),
            )

    async def load(self, key: str) -> str | None:
        async with self._pool.connection() as db:
            found = await db.execute(
                "select memory::text from orchestrator.memory where jira_key = %s", (key,)
            )
            row = await found.fetchone()
            return str(row[0]) if row else None
