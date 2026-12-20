from uuid import uuid4

from psycopg_pool import AsyncConnectionPool

from orchestrator.memory import PostgresMemory


async def test_the_latest_context_is_kept(database_url):
    async with AsyncConnectionPool(database_url, open=False) as pool:
        memory = PostgresMemory(pool)
        await memory.prepare()
        await memory.prepare()
        key = f"T-{uuid4()}"
        assert await memory.load(key) is None
        await memory.save(key, '{"a": 1}')
        await memory.save(key, '{"a": "é"}')
        assert await memory.load(key) == '{"a": "é"}'
