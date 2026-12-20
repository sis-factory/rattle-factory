"""Stand-ins that keep everything in memory. Where tests/ has a check for both, the Postgres version
passes the same one."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from contracts.models import JiraGrant, Level, Outage, Snapshot, Spent, StateChange, WorkRules
from decisions.cost import limit_for
from gateway.inbox import LONGEST_BREAK, WAIT_FOR_MISSED
from orchestrator.store import snapshot_of


class MemoryInbox:
    def __init__(self) -> None:
        self._rows: dict[str, tuple[datetime, bytes]] = {}
        self._finished: dict[str, str | None] = {}
        self.now: Callable[[], datetime] = lambda: datetime.now(UTC)
        self._alive: datetime | None = None
        self._outages: dict[int, tuple[Outage, datetime]] = {}

    async def put(self, delivery_id: str, body: bytes, happened_at: datetime | None = None) -> bool:
        new = delivery_id not in self._rows
        self._rows.setdefault(delivery_id, (happened_at or self.now(), body))
        return new

    async def pending(self, limit: int) -> list[tuple[str, bytes]]:
        rows = [(at, key, body) for key, (at, body) in self._rows.items()]
        rows.sort(key=lambda row: row[0])
        return [(key, body) for _, key, body in rows if key not in self._finished][:limit]

    async def done(self, delivery_id: str) -> None:
        self._finished[delivery_id] = None

    async def reject(self, delivery_id: str, why: str) -> None:
        self._finished[delivery_id] = why

    async def beat(self) -> None:
        before, self._alive = self._alive, self.now()
        if before and self._alive - before > LONGEST_BREAK:
            await self.missed(self._alive - before)

    async def missed(self, time: timedelta) -> None:
        one = Outage(id=len(self._outages) + 1, since=self.now() - time)
        self._outages[one.id] = (one, self.now())

    async def outages(self) -> list[Outage]:
        return [one for one, _ in self._outages.values()]

    async def caught_up(self, outage_id: int) -> None:
        del self._outages[outage_id]

    async def must_wait(self) -> bool:
        return any(self.now() - at < WAIT_FOR_MISSED for _, at in self._outages.values())


class MemoryContext:
    def __init__(self) -> None:
        self.saved: dict[str, str] = {}

    async def save(self, key: str, text: str) -> None:
        self.saved[key] = text

    async def load(self, key: str) -> str | None:
        return self.saved.get(key)


class MemoryEventStore:
    def __init__(self) -> None:
        self.changes: list[StateChange] = []

    async def append(self, change: StateChange) -> None:
        if all(old.event_id != change.event_id for old in self.changes):
            self.changes.append(change)

    async def latest(self, key: str) -> Snapshot | None:
        own = [c for c in await self.history(key) if c.decision.allowed]
        return snapshot_of(own[-1]) if own else None

    async def history(self, key: str) -> list[StateChange]:
        return [c for c in self.changes if c.item.jira_key == key and not c.item.task]

    async def tasks(self, key: str) -> dict[int, Snapshot]:
        own = [c for c in self.changes if c.item.jira_key == key and c.decision.allowed]
        return {c.item.task: snapshot_of(c) for c in own if c.item.task}


class MemorySpending:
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


class MemoryPeople:
    def __init__(self) -> None:
        self.held: dict[str, tuple[JiraGrant, int]] = {}

    async def load(self, account_id: str) -> tuple[JiraGrant, int] | None:
        return self.held.get(account_id)

    async def save(self, grant: JiraGrant, replaces: int | None = None) -> bool:
        version = self.held[grant.account_id][1] if grant.account_id in self.held else 0
        if replaces is not None and replaces != version:
            return False
        self.held[grant.account_id] = (grant, version + 1)
        return True

    async def forget(self, account_id: str) -> None:
        self.held.pop(account_id, None)
