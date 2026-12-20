from uuid import uuid4

import psycopg
import pytest
from psycopg_pool import AsyncConnectionPool

from contracts.models import StateChange
from contracts.states import StoryState, TaskState
from orchestrator.store import PostgresEventStore
from tests.stand_ins import MemoryEventStore


def change(key, before, after, trigger, allowed=True, stack=(), task=None):
    return StateChange(
        event_id=uuid4(),
        correlation_id=uuid4(),
        occurred_at="2026-12-20T10:00:00Z",
        item={
            "kind": "task" if task else "story",
            "team": "pay",
            "repo": "shop",
            "jira_key": key,
            "task": task,
        },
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

    # Tasks are logged under their story's key, and never mistaken for the story.
    assert await store.tasks(key) == {}
    for one in (
        change(key, "task.held", "task.queued", "approve", task=1),
        change(key, "task.held", "task.queued", "approve", task=12),
        change(key, "task.queued", "task.coding", "sandbox_free", task=1),
    ):
        await store.append(one)
    assert {n: s.state for n, s in (await store.tasks(key)).items()} == {
        1: TaskState.CODING,
        12: TaskState.QUEUED,
    }
    assert await store.latest(key) == latest and len(await store.history(key)) == 3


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
