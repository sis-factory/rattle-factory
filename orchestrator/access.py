"""Whether a person may do something, asked again at every step."""

import contextlib
import logging
from collections.abc import Mapping
from dataclasses import dataclass

from temporalio import activity

from contracts.models import AccessFacts, Project, Reason
from contracts.ports import (
    AgentFailed,
    Directory,
    NotLinked,
    PermissionRules,
    PersonalAccess,
    TicketSource,
)
from contracts.states import Event, TaskState
from decisions.order import rules_of
from decisions.permissions import decide
from decisions.two_checks import both
from orchestrator.carry import Check
from orchestrator.messages import Checked
from orchestrator.order import OrderKeeper

log = logging.getLogger(__name__)


@dataclass
class Access:
    tickets: TicketSource
    personal: PersonalAccess
    directory: Directory
    rules: PermissionRules  # the second check, beside decisions/permissions.py
    order: OrderKeeper
    projects: Mapping[str, Project]
    link_url: str  # where people link their account

    @activity.defn
    async def check(self, ask: Check) -> Checked:
        """Ask every system again, every time. Access may have changed since the last step."""
        signal = ask.signal
        account = signal.actor_account_id
        user = await self.directory.find_by_jira(account) if account else None
        facts = AccessFacts(
            linked=False,
            enabled=False,
            roles=frozenset(),
            jira_linked=False,
            can_edit_ticket=False,
            can_touch_related=False,
            can_read_repo=False,
            can_write_repo=False,
            service_account_can_edit_ticket=False,
        )
        if user and account:
            person = await self.directory.facts(user, signal.item.team, signal.item.repo)
            known = {"linked": True, **person.model_dump()}
            with contextlib.suppress(NotLinked):
                known |= await self._in_jira(ask, account)
            facts = facts.model_copy(update=known)
        direct = not rules_of(self.projects, signal.item.jira_key).stories_into_tasks
        python = decide(facts, ask.state, signal.event, direct=direct)
        rattle = await self.rules.decide(facts, ask.state, signal.event, direct=direct)
        decision = both(python, rattle)
        if decision.reason is Reason.DECIDERS_DISAGREE:
            log.error("the rules disagree: Python %s, Rattle %s", python.reason, rattle)
        if decision.reason is Reason.JIRA_NOT_LINKED:
            how = f"{decision.detail} Open {self.link_url}/link and then give your command again."
            decision = decision.model_copy(update={"detail": how})
        waits: list[str] = []
        if decision.allowed and signal.event is Event.ACCEPT:
            waits = await self.order.unfinished(signal.item.jira_key)
        return Checked(decision=decision, user=user, direct=direct, waits_for=tuple(waits))

    async def _in_jira(self, ask: Check, account: str) -> dict[str, bool]:
        key = ask.signal.item.jira_key
        return {
            "can_edit_ticket": await self.personal.can_edit(key, account),
            "can_touch_related": await self._related(ask, account),
            "service_account_can_edit_ticket": await self.tickets.service_account_can_edit(key),
            "jira_linked": True,
        }

    async def _related(self, ask: Check, account: str) -> bool:
        for key in ask.touches:
            if not await self.personal.can_edit(key, account):
                return False
        return not ask.creates or await self.personal.can_create(ask.signal.item.jira_key, account)

    async def still_allowed(self, order: Check | None) -> str:
        """An agent works for a person, so that person's access is checked again as it starts."""
        if order is None or order.signal.actor_account_id is None:
            raise AgentFailed("It isn't known who asked for this. Please give the command again.")
        checked = await self.check(order)
        if not checked.decision.allowed:
            who = checked.user.display_name if checked.user else "The person who asked"
            raise AgentFailed(f"{who} may no longer do this: {checked.decision.detail}")
        return order.signal.actor_account_id

    async def may_write(self, order: Check | None) -> None:
        """Changing code needs the person's own write access, whichever command led here."""
        await self.still_allowed(order)
        assert order is not None  # noqa: S101 - checked in the line above
        signal = order.signal.model_copy(update={"event": Event.CHANGE_CODE})
        checked = await self.check(Check(signal=signal, state=TaskState.CODING))
        if not checked.decision.allowed:
            who = checked.user.display_name if checked.user else "The person who asked"
            raise AgentFailed(
                f"{who} can't have code changed: {checked.decision.detail} Someone who may change"
                " the code can write @ai retry."
            )
