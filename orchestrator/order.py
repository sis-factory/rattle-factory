"""Applies the order of work to real tickets and pull requests. What must come first is read from
Jira each time, so people can change it there with ordinary "is blocked by" links."""

from collections.abc import Mapping
from dataclasses import dataclass

from contracts.models import Linked, Project
from contracts.ports import CodeHost, EventStore, TicketSource
from contracts.states import EpicState, ItemKind, State, StoryState
from decisions.order import base_of, branch_of, may_merge, ticket_of

_CANCELLED: frozenset[State] = frozenset({EpicState.CANCELLED, StoryState.CANCELLED})


@dataclass
class OrderKeeper:
    tickets: TicketSource
    code: CodeHost
    events: EventStore
    projects: Mapping[str, Project]

    def _repo(self, key: str) -> str | None:
        project = self.projects.get(key.rsplit("-", 1)[0])
        return project.repo if project else None

    async def cancelled(self, key: str) -> bool:
        latest = await self.events.latest(key)
        return latest is not None and latest.state in _CANCELLED

    async def _before(self, key: str) -> list[Linked]:
        """Everything that has to come first: what blocks this ticket, and its own parts."""
        found = [*await self.tickets.blockers(key), *await self.tickets.children(key)]
        return [one for one in found if not await self.cancelled(one.key)]

    async def unfinished(self, key: str) -> list[str]:
        return [one.key for one in await self._before(key) if not one.done]

    async def _parents(self, key: str) -> list[str]:
        repo, parents = self._repo(key), []
        for parent in await self.tickets.ancestors(key):
            if self._repo(parent) != repo:
                break  # work in another repository has its own branches
            parents.append(parent)
        return parents

    async def open_branch(self, kind: ItemKind, key: str) -> tuple[str, str]:
        """Creates the ticket's branch, and those above it that don't exist yet."""
        repo = self.projects[key.rsplit("-", 1)[0]].repo
        base = await self.code.main_branch(repo)
        chain = [(ItemKind.EPIC, p) for p in reversed(await self._parents(key))]
        name = base
        for one_kind, one in [*chain, (kind, key)]:
            base, name = name, branch_of(one_kind, one)
            await self.code.ensure_branch(repo, name, base)
        return name, base

    async def _is_merged(self, one: Linked) -> bool:
        repo, branch = self._repo(one.key), branch_of(one.kind, one.key)
        if repo is None:
            return one.done
        if await self.code.was_merged(repo, branch):
            return True
        # Finished without any code, such as a story that only needed a decision.
        return one.done and not await self.code.has_branch(repo, branch)

    async def recheck(self, repo: str) -> None:
        """Sets the check that GitHub requires, on every open pull request."""
        main = await self.code.main_branch(repo)
        for pull in await self.code.open_pulls(repo):
            ticket = ticket_of(pull.head)
            if ticket is None or self._repo(ticket[1]) != repo:
                await self.code.set_check(repo, pull.sha, True, "Not a branch of the factory")
                continue
            base = base_of(await self._parents(ticket[1]), main)
            waits = [b.key for b in await self._before(ticket[1]) if not await self._is_merged(b)]
            await self.code.set_check(repo, pull.sha, *may_merge(pull.base, base, waits))
