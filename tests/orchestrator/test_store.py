from uuid import uuid4

import psycopg
import pytest
from psycopg_pool import AsyncConnectionPool

from contracts.models import StateChange
from contracts.states import StoryState
from orchestrator.store import MemoryEventStore, PostgresEventStore


def change(key, before, after, trigger, allowed=True, stack=()):
    return StateChange(
        event_id=uuid4(),
        correlation_id=uuid4(),
        occurred_at="2026-12-20T10:00:00Z",
        item={"kind": "story", "team": "pay", "repo": "shop", "jira_key": key},
        from_state=before,
        to_state=after,
        resume_stack=stack,
        trigger=trigger,
        source="jira",
        performed_by="software-factory",
        decision={"allowed": allowed, "reason": "allowed" if allowed else "missing_role"},
        workflow_id="w",
        run_id="r",
    )


async def check_store(store):
    key = f"PAY-{uuid4().int % 10**9 + 1}"
    assert await store.latest(key) is None
    first = change(key, "story.waiting", "story.designing", "start")
    paused = change(key, "story.designing", "story.paused", "stop", stack=["story.designing"])
    refused = change(key, "story.paused", "story.paused", "resume", allowed=False)
    for one in (first, first, paused, refused):  # a retry writes the same change twice
        await store.append(one)
    assert await store.history(key) == [first, paused, refused]
    latest = await store.latest(key)
    assert latest.state is StoryState.PAUSED and latest.resume_stack == (StoryState.DESIGNING,)


async def test_memory_store():
    await check_store(MemoryEventStore())


async def test_postgres_store(database_url):
    async with AsyncConnectionPool(database_url, open=False) as pool:
        store = PostgresEventStore(pool)
        await store.prepare()
        await store.prepare()
        await check_store(store)
        for tamper in (
            "delete from orchestrator.state_changes",
            "update orchestrator.state_changes set allowed = true",
            "truncate orchestrator.state_changes",
        ):
            with pytest.raises(psycopg.errors.RaiseException):
                async with pool.connection() as db:
                    await db.execute(tamper)
