"""Everything the workflow does to the outside world. Each one is safe to retry."""

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Mapping
from dataclasses import dataclass

from temporalio import activity

from contracts.models import (
    AccessFacts,
    AgentTurn,
    CodeChange,
    CodeRequest,
    DraftTask,
    ItemRef,
    Model,
    PermissionDecision,
    PlanRequest,
    Project,
    Reason,
    ReopenRequest,
    ReopenReview,
    Signal,
    Snapshot,
    StateChange,
    UserRef,
    WorkRules,
    fingerprint,
)
from contracts.ports import (
    AgentFailed,
    CodeHost,
    Coder,
    Directory,
    EventStore,
    Memory,
    NotLinked,
    PermissionRules,
    PersonalAccess,
    Planner,
    Sandbox,
    SignalSender,
    Spending,
    TicketSource,
)
from contracts.states import Event, ItemKind, TaskState
from decisions.coding import apply, problems, without_mentions
from decisions.order import branch_of, task_branch
from decisions.permissions import decide
from decisions.two_checks import both
from orchestrator.budget import TicketBudget
from orchestrator.carry import Carry, Check, TaskRun
from orchestrator.order import OrderKeeper

log = logging.getLogger(__name__)


class Checked(Model):
    decision: PermissionDecision
    user: UserRef | None = None
    direct: bool = False  # this team works on stories without splitting them into tasks
    waits_for: tuple[str, ...] = ()  # tickets that must be finished before this one


class PlanWork(Model):
    """``order`` is whose command this is. It stays here and is never sent to the model."""

    order: Check | None
    request: PlanRequest


class ReopenWork(Model):
    order: Check | None
    request: ReopenRequest


class Loaded(Model):
    now: Snapshot | None = None
    memory: Carry | None = None


class Save(Model):
    key: str
    carry: Carry


class Reply(Model):
    key: str
    text: str
    dedupe_key: str


class Labels(Model):
    key: str
    remove: str | None = None
    add: str | None = None


class NewStory(Model):
    parent: ItemRef
    title: str
    detail: str = ""
    dedupe_key: str
    feature: bool = False


class SetOrder(Model):
    """Which tickets each ticket has to wait for, within one plan."""

    repo: str
    needs: dict[str, tuple[str, ...]]


class Branch(Model):
    name: str
    base: str


class TaskWork(Model):
    """One step for one task. ``order`` is whose command this is."""

    order: Check | None
    item: ItemRef  # the story
    task: DraftTask
    design: str
    run: TaskRun


class Written(Model):
    base: str
    change: CodeChange
    cost: str = ""


class Tested(Model):
    ok: bool
    why: str = ""


class Opened(Model):
    number: int
    url: str


TEST_COMMAND = ("pytest", "-q", "-p", "no:cacheprovider")
TEST_SECONDS = 300


async def _with_heartbeat[T](work: Awaitable[T]) -> T:
    """Lets Temporal notice a dead worker quickly, and stop an agent that isn't needed."""

    async def beat() -> None:
        while True:
            activity.heartbeat()
            await asyncio.sleep(5)

    beating = asyncio.create_task(beat())
    try:
        return await work
    finally:
        beating.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await beating


@dataclass
class Activities:
    tickets: TicketSource
    access: PersonalAccess
    directory: Directory
    events: EventStore
    planner: Planner
    signals: SignalSender
    memory: Memory
    link_url: str  # where people link their account
    projects: Mapping[str, Project]
    spending: Spending
    code: CodeHost
    coder: Coder
    sandbox: Sandbox
    rules: PermissionRules

    @property
    def _order(self) -> OrderKeeper:
        return OrderKeeper(self.tickets, self.code, self.events, self.projects, self.signals)

    def _rules(self, key: str) -> WorkRules:
        """Read each time, so a changed setting counts from the next step on."""
        return self.projects[key.rsplit("-", 1)[0]].rules

    def _budget(self, key: str) -> TicketBudget:
        return TicketBudget(self.spending, key, self._rules(key))

    @activity.defn
    async def load(self, key: str) -> Loaded:
        saved = await self.memory.load(key)
        return Loaded(
            now=await self.events.latest(key),
            memory=Carry.model_validate_json(saved) if saved else None,
        )

    @activity.defn
    async def save(self, save: Save) -> None:
        await self.memory.save(save.key, save.carry.model_dump_json())

    @activity.defn
    async def record(self, change: StateChange) -> None:
        await self.events.append(change)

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
        direct = not self._rules(signal.item.jira_key).stories_into_tasks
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
            waits = await self._order.unfinished(signal.item.jira_key)
        return Checked(decision=decision, user=user, direct=direct, waits_for=tuple(waits))

    async def _in_jira(self, ask: Check, account: str) -> dict[str, bool]:
        key = ask.signal.item.jira_key
        return {
            "can_edit_ticket": await self.access.can_edit(key, account),
            "can_touch_related": await self._related(ask, account),
            "service_account_can_edit_ticket": await self.tickets.service_account_can_edit(key),
            "jira_linked": True,
        }

    async def _related(self, ask: Check, account: str) -> bool:
        for key in ask.touches:
            if not await self.access.can_edit(key, account):
                return False
        return not ask.creates or await self.access.can_create(ask.signal.item.jira_key, account)

    async def _still_allowed(self, order: Check | None) -> str:
        """An agent works for a person, so that person's access is checked again as it starts."""
        if order is None or order.signal.actor_account_id is None:
            raise AgentFailed("It isn't known who asked for this. Please give the command again.")
        checked = await self.check(order)
        if not checked.decision.allowed:
            who = checked.user.display_name if checked.user else "The person who asked"
            raise AgentFailed(f"{who} may no longer do this: {checked.decision.detail}")
        return order.signal.actor_account_id

    @activity.defn
    async def reply(self, reply: Reply) -> None:
        await self.tickets.comment(reply.key, reply.text, reply.dedupe_key)

    @activity.defn
    async def labels(self, labels: Labels) -> None:
        await self.tickets.swap_label(labels.key, labels.remove, labels.add)

    @activity.defn
    async def create_story(self, story: NewStory) -> str:
        return await self.tickets.create_child(
            story.parent, story.title, story.detail, story.dedupe_key, feature=story.feature
        )

    @activity.defn
    async def plan(self, work: PlanWork) -> AgentTurn:
        account, request = await self._still_allowed(work.order), work.request
        text = await self.tickets.read(request.item.jira_key)
        parent = request.item.parent_key
        epic = ""
        if parent:
            # The factory's own account may see more than the person. The agent may not.
            seen = await self.access.can_view(parent, account)
            epic = (
                await self.tickets.read(parent) if seen else "Hidden: the requester can't see it."
            )
        features = await self._into_features(request)
        read = {"ticket_text": text, "epic_text": epic, "into_features": features}
        budget = self._budget(request.item.jira_key)
        turn = await _with_heartbeat(self.planner.plan(request.model_copy(update=read), budget))
        cost = await budget.describe()
        if turn.proposal is None:
            return turn.model_copy(update={"cost": cost})
        made = {"ticket_version": fingerprint(text), "into_features": features}
        return AgentTurn(proposal=turn.proposal.model_copy(update=made), cost=cost)

    async def _into_features(self, request: PlanRequest) -> bool:
        key = request.item.jira_key
        if request.item.kind is not ItemKind.EPIC:
            return False
        if request.existing:
            return request.existing[0].is_feature  # an epic goes on the way it began
        if not self._rules(key).epics_into_features or await self.tickets.is_feature(key):
            return False
        if not await self.tickets.has_features(key):
            raise AgentFailed(
                "This project is set to split epics into features, but its Jira has no Feature"
                " type between Epic and Story. Please ask an admin."
            )
        return True

    @activity.defn
    async def review_reopening(self, work: ReopenWork) -> ReopenReview:
        await self._still_allowed(work.order)
        request = work.request
        text = await self.tickets.read(request.item.jira_key)
        full = request.model_copy(update={"ticket_text": text})
        return await _with_heartbeat(
            self.planner.review_reopening(full, self._budget(request.item.jira_key))
        )

    @activity.defn
    async def background(self, request: ReopenRequest) -> str:
        """What is known about cancelled work: who ended it, how far it got, what changed."""
        lines = []
        history = [
            c for c in await self.events.history(request.item.jira_key) if c.decision.allowed
        ]
        ends = [c for c in history if c.trigger in {Event.CANCEL, Event.REJECT}]
        if ends:
            end = ends[-1]
            who = end.invoked_by.display_name if end.invoked_by else "the factory, after waiting"
            stage = end.from_state.value.split(".")[1].replace("_", " ")
            lines.append(f"Ended on {end.occurred_at:%d %B %Y} by {who}, while it was: {stage}.")
            reason = end.command.text if end.command else ""
            lines.append(f"Reason given: {reason}" if reason else "No reason was given.")
        if request.previous is None:
            lines.append("No earlier plan is kept, so it would start from the ticket.")
        else:
            lines.append(f"The earlier plan is kept. It has {len(request.previous.items)} parts.")
            now = fingerprint(await self.tickets.read(request.item.jira_key))
            same = now == request.previous.ticket_version
            lines.append(f"The ticket text has {'not ' if same else ''}changed since that plan.")
        return "\n".join(lines)

    @activity.defn
    async def notify(self, signal: Signal) -> None:
        """Tell another ticket's workflow, starting it if it isn't running."""
        await self.signals.send(signal)

    @activity.defn
    async def set_order(self, order: SetOrder) -> None:
        for key, needs in order.needs.items():
            await self.tickets.set_blockers(key, set(needs), set(order.needs) - {key})
        await self.signals.recheck(order.repo)

    @activity.defn
    async def look_at_order(self, repo: str) -> None:
        await self.signals.recheck(repo)

    @activity.defn
    async def open_branch(self, item: ItemRef) -> Branch:
        name, base = await self._order.open_branch(item.kind, item.jira_key)
        return Branch(name=name, base=base)

    @activity.defn
    async def recheck(self, repo: str) -> None:
        await _with_heartbeat(self._order.recheck(repo))

    @activity.defn
    async def keep_order(self, signal: Signal) -> None:
        """Someone moved or linked a ticket in Jira. Work that is closed too early goes back."""
        key = signal.item.jira_key
        if signal.moved_from and await self.tickets.is_done(key):
            known = await self.events.latest(key)
            ours = known is not None or signal.item.kind is not ItemKind.EPIC
            waits = await self._order.unfinished(key) if ours else []
            if waits and not await self._order.cancelled(key):
                back = await self.tickets.move_back(key, signal.moved_from)
                did = "I moved this back" if back else "Please move this back"
                text = f"{did}: {', '.join(waits)} must be finished first."
                await self.tickets.comment(key, text, f"{signal.delivery_id}:order")
        await self.signals.recheck(signal.item.repo)

    async def _may_write(self, order: Check | None) -> None:
        """Changing code needs the person's own write access, whichever command led here."""
        await self._still_allowed(order)
        assert order is not None  # noqa: S101 - checked in the line above
        signal = order.signal.model_copy(update={"event": Event.CHANGE_CODE})
        checked = await self.check(Check(signal=signal, state=TaskState.CODING))
        if not checked.decision.allowed:
            who = checked.user.display_name if checked.user else "The person who asked"
            raise AgentFailed(
                f"{who} can't have code changed: {checked.decision.detail} Someone who may change"
                " the code can write @ai retry."
            )

    @activity.defn
    async def write_code(self, work: TaskWork) -> Written:
        await self._may_write(work.order)
        key, repo = work.item.jira_key, work.item.repo
        if self.coder.sends_code_away and not self._rules(key).code_to_claude:
            raise AgentFailed(
                "This project doesn't allow its source code to be sent to Claude, so there is"
                " nothing I can write. An admin can change the setting code_to_claude."
            )
        base = await self.code.tip(repo, branch_of(ItemKind.STORY, key))
        request = CodeRequest(
            task=work.task,
            design=work.design,
            files=await _with_heartbeat(self.code.files(repo, base)),
            previous=work.run.change,
            feedback=work.run.feedback,
        )
        budget = self._budget(key)
        change = await _with_heartbeat(self.coder.change(request, budget))
        return Written(base=base, change=change, cost=await budget.describe())

    @activity.defn
    async def test_code(self, work: TaskWork) -> Tested:
        """The checks come first, so a change that breaks a rule never runs at all."""
        change = work.run.change
        assert change is not None  # noqa: S101 - the workflow tests only what was written
        files = await _with_heartbeat(self.code.files(work.item.repo, work.run.base))
        if found := problems(files, change):
            return Tested(ok=False, why="\n".join(found))
        ran = await _with_heartbeat(
            self.sandbox.run(apply(files, change), TEST_COMMAND, TEST_SECONDS)
        )
        return Tested(ok=ran.ok, why="" if ran.ok else f"The tests failed:\n{ran.output[-6000:]}")

    @activity.defn
    async def open_pull(self, work: TaskWork) -> Opened:
        """Can be repeated at any point: what exists already is used and never overwritten."""
        await self._may_write(work.order)
        key, repo, run, change = work.item.jira_key, work.item.repo, work.run, work.run.change
        assert change is not None  # noqa: S101 - the workflow publishes only what was tested
        branch = task_branch(key, work.task.number, run.attempt)
        title = without_mentions(f"{key} task {work.task.number}: {work.task.title}")
        if not await self.code.has_branch(repo, branch):
            commit = await self.code.commit(repo, run.base, change, title)
            await self.code.new_branch(repo, branch, commit)
        pull = await self.code.find_pull(repo, branch)
        if pull is None:
            text = (
                f"{without_mentions(change.summary)}\n\n"
                f"Written by {change.made_by} for {key}. The tests passed in a sandbox. A person"
                " reviews and merges this."
            )
            base = branch_of(ItemKind.STORY, key)
            pull = await self.code.open_pull(repo, branch, base, title[:250], text)
        await self.signals.recheck(repo)
        return Opened(number=pull.number, url=pull.url)
