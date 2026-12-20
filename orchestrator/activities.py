"""What the ticket workflow does to the outside world. Each step is safe to retry."""

from collections.abc import Mapping
from dataclasses import dataclass

from temporalio import activity

from contracts.models import (
    AgentTurn,
    ItemRef,
    PlanRequest,
    Project,
    ReopenRequest,
    ReopenReview,
    Signal,
    StateChange,
    fingerprint,
)
from contracts.ports import (
    AgentFailed,
    EventStore,
    Memory,
    PersonalAccess,
    Planner,
    SignalSender,
    Spending,
    TicketSource,
)
from contracts.states import Event, ItemKind
from decisions.order import rules_of
from orchestrator.access import Access
from orchestrator.budget import TicketBudget
from orchestrator.carry import Carry
from orchestrator.heartbeat import with_heartbeat
from orchestrator.messages import (
    Branch,
    Labels,
    Loaded,
    NewStory,
    PlanWork,
    ReopenWork,
    Reply,
    Save,
    SetOrder,
)
from orchestrator.order import OrderKeeper


@dataclass
class Activities:
    access: Access
    personal: PersonalAccess
    tickets: TicketSource
    events: EventStore
    planner: Planner
    signals: SignalSender
    memory: Memory
    order: OrderKeeper
    spending: Spending
    projects: Mapping[str, Project]

    def _budget(self, key: str) -> TicketBudget:
        return TicketBudget(self.spending, key, rules_of(self.projects, key))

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
        account, request = await self.access.still_allowed(work.order), work.request
        text = await self.tickets.read(request.item.jira_key)
        parent = request.item.parent_key
        epic = ""
        if parent:
            # The factory's own account may see more than the person. The agent may not.
            seen = await self.personal.can_view(parent, account)
            epic = (
                await self.tickets.read(parent) if seen else "Hidden: the requester can't see it."
            )
        features = await self._into_features(request)
        read = {"ticket_text": text, "epic_text": epic, "into_features": features}
        budget = self._budget(request.item.jira_key)
        turn = await with_heartbeat(self.planner.plan(request.model_copy(update=read), budget))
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
        if not rules_of(self.projects, key).epics_into_features or await self.tickets.is_feature(
            key
        ):
            return False
        if not await self.tickets.has_features(key):
            raise AgentFailed(
                "This project is set to split epics into features, but its Jira has no Feature"
                " type between Epic and Story. Please ask an admin."
            )
        return True

    @activity.defn
    async def review_reopening(self, work: ReopenWork) -> ReopenReview:
        await self.access.still_allowed(work.order)
        request = work.request
        text = await self.tickets.read(request.item.jira_key)
        full = request.model_copy(update={"ticket_text": text})
        return await with_heartbeat(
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
        name, base = await self.order.open_branch(item.kind, item.jira_key)
        return Branch(name=name, base=base)

    @activity.defn
    async def recheck(self, repo: str) -> None:
        await with_heartbeat(self.order.recheck(repo))

    @activity.defn
    async def keep_order(self, signal: Signal) -> None:
        """Someone moved or linked a ticket in Jira. Work that is closed too early goes back."""
        key = signal.item.jira_key
        if signal.moved_from and await self.tickets.is_done(key):
            known = await self.events.latest(key)
            ours = known is not None or signal.item.kind is not ItemKind.EPIC
            waits = await self.order.unfinished(key) if ours else []
            if waits and not await self.order.cancelled(key):
                back = await self.tickets.move_back(key, signal.moved_from)
                did = "I moved this back" if back else "Please move this back"
                text = f"{did}: {', '.join(waits)} must be finished first."
                await self.tickets.comment(key, text, f"{signal.delivery_id}:order")
        await self.signals.recheck(signal.item.repo)
