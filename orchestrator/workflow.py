"""One workflow per ticket. It waits, asks the rules, and records what happened.

It decides nothing itself: the rules are in ``decisions`` and the diagram in ``contracts``.
"""

import asyncio
from collections.abc import Awaitable
from datetime import datetime, timedelta
from typing import Any

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, ApplicationError

with workflow.unsafe.imports_passed_through():
    from contracts.models import (
        AgentTurn,
        Command,
        Exchange,
        ExistingStory,
        ItemRef,
        ParseProblem,
        PermissionDecision,
        PlanRequest,
        Proposal,
        Reason,
        ReopenRequest,
        ReopenReview,
        Signal,
        Snapshot,
        Source,
        StateChange,
        UserRef,
        Verb,
    )
    from contracts.states import (
        CLOSED,
        NUMBERS,
        WAITS_FOR_PERSON,
        EpicState,
        Event,
        ItemKind,
        State,
        StoryState,
        TaskState,
    )
    from decisions.coding import may_try_again, next_task
    from decisions.commands import replies_for
    from decisions.moves import next_state, select_tasks
    from decisions.reopening import questions_for, reopen_at
    from orchestrator.access import Access
    from orchestrator.activities import Activities
    from orchestrator.carry import Carry, Check, TaskRun
    from orchestrator.coding import Coding
    from orchestrator.messages import (
        Branch,
        Checked,
        Labels,
        Loaded,
        NewStory,
        Opened,
        PlanWork,
        ReopenWork,
        Reply,
        Save,
        SetOrder,
        TaskWork,
        Tested,
        Written,
    )

WAIT_LIMIT = timedelta(days=30)
QUESTION_ROUNDS = 3  # after this the agent must propose, and state what it assumed
_AGENT_WORKS: frozenset[State] = frozenset({EpicState.DRAFTING_PLAN, StoryState.DESIGNING})
_EXPIRED: frozenset[State] = frozenset({EpicState.EXPIRED, StoryState.EXPIRED})
_QUESTION: frozenset[State] = frozenset({EpicState.QUESTION_OPEN, StoryState.QUESTION_OPEN})
_ANSWERED: frozenset[State] = frozenset({EpicState.ANSWERED, StoryState.ANSWERED})
_APPROVING: frozenset[State] = frozenset({EpicState.PLAN_TO_APPROVE, StoryState.TASKS_TO_APPROVE})
_CANCELLED: frozenset[State] = frozenset({EpicState.CANCELLED, StoryState.CANCELLED})
_REOPENING: frozenset[State] = frozenset({EpicState.REOPENING, StoryState.REOPENING})
# Moves that can start work on a story as a whole.
_STARTS_WORK = frozenset({Event.START, Event.CHANGES, Event.CONFIRM})
# What happens to a story also happens to its tasks that aren't finished.
_WITH_TASKS = {
    **{
        e: e
        for e in (
            Event.STOP, Event.RESUME, Event.RETRY, Event.LIMIT_REACHED, Event.TIMED_OUT,
            Event.RESTART, Event.CANCEL,
        )
    },
    Event.SEND_BACK: Event.CANCEL,
    Event.REDESIGN: Event.CANCEL,
}  # fmt: skip
_TASK_WORK: dict[State, Any] = {
    TaskState.CODING: Coding.write_code,
    TaskState.CHECKING: Coding.test_code,
    TaskState.CI_RUNNING: Coding.open_pull,
}
_FACTORY = "software-factory"

_PROBLEMS = {
    ParseProblem.EMPTY: "I saw @ai, but no request after it.",
    ParseProblem.BAD_TASK_LIST: "I couldn't read those task numbers. Try: @ai approve 1-2",
    ParseProblem.REASON_REQUIRED: "Please add what should change, or why, after the command.",
}


def label(state: State) -> str:
    name = state.value.split(".")[1].replace("_", " ")
    return f"{name} ({NUMBERS[state]})" if state in NUMBERS else name


@workflow.defn
class TicketWorkflow:
    def __init__(self) -> None:
        self._queue: list[Signal] = []
        self._seen: list[str] = []
        self._now = Snapshot(state=EpicState.NEW)
        self._deadline: datetime | None = None
        self._proposal: Proposal | None = None
        self._feedback = ""
        self._approved: frozenset[int] = frozenset()
        self._questions: tuple[str, ...] = ()
        self._conversation: tuple[Exchange, ...] = ()
        self._rounds = 0
        self._reopening: tuple[Exchange, ...] = ()  # what was asked and answered to reopen
        self._background = ""
        self._review: ReopenReview | None = None
        self._order: Check | None = None  # whose command the current work is done for
        self._trouble = ""
        self._direct = False  # the team works on stories without splitting them
        self._cost = ""
        self._stories: tuple[ExistingStory, ...] = ()
        self._sent_back: list[ItemRef] = []
        self._tasks: dict[int, TaskRun] = {}  # the approved ones, by number
        self._attempts: dict[int, int] = {}
        self._agent: asyncio.Task[Any] | None = None

    @workflow.signal
    def receive(self, signal: Signal) -> None:
        if signal.delivery_id not in self._seen:
            self._seen = [*self._seen[-499:], signal.delivery_id]
            self._queue.append(signal)

    @workflow.query
    def where(self) -> Snapshot:
        return self._now

    @workflow.run
    async def run(self, item: ItemRef, carry: Carry | None) -> None:
        self._item = item
        if carry:
            self._restore(carry)
        else:
            first = EpicState.NEW if item.kind is ItemKind.EPIC else StoryState.WAITING
            loaded: Loaded = await self._do(Activities.load, item.jira_key)
            if loaded.memory:
                self._restore(loaded.memory)
                if workflow.now() - loaded.memory.saved_at > WAIT_LIMIT:
                    self._forget()
            self._now = loaded.now or Snapshot(state=first)

        while True:
            if self._queue:
                await self._handle(self._queue.pop(0))
                continue
            if self._now.state in CLOSED or self._now.state in {EpicState.NEW, StoryState.WAITING}:
                await self._do(Activities.save, Save(key=item.jira_key, carry=self._carry()))
                if self._queue:
                    continue
                return  # nothing to wait for; the next signal starts a new run
            if self._now.state in _ANSWERED:
                await self._move_by_factory(Event.CONTEXT_RESTORED)
                continue
            if self._now.state is StoryState.IN_DELIVERY and await self._next_task():
                continue
            if workflow.info().is_continue_as_new_suggested() and self._agent is None:
                workflow.continue_as_new(args=[item, self._carry()])
            await self._wait()

    # --- waiting -------------------------------------------------------------------------

    async def _wait(self) -> None:
        if self._agent is None:
            self._start_agent()
        agent = self._agent
        limit = None
        if self._deadline:
            limit = max(self._deadline - workflow.now(), timedelta(seconds=1))
        try:
            await workflow.wait_condition(
                lambda: bool(self._queue) or bool(agent and agent.done()), timeout=limit
            )
        except TimeoutError:
            # After 30 days waiting it expires; 30 days later it is closed, and can be reopened.
            expired = self._now.state in _EXPIRED
            await self._move_by_factory(Event.CANCEL if expired else Event.TIMED_OUT)
            return
        if agent and agent.done() and not self._queue:
            self._agent = None
            try:
                result = agent.result()
            except Exception as error:
                await self._agent_failed(error)
                return
            if isinstance(result, ReopenReview):
                await self._reviewed(result)
            elif isinstance(result, AgentTurn):
                await self._planned(result)
            else:
                await self._task_went_on(result)

    def _start_agent(self) -> None:
        work: Any
        ask: PlanWork | ReopenWork | TaskWork
        attempts = 3  # each one costs money, so there are few, with time between them
        if self._now.state in _AGENT_WORKS:
            work = Activities.plan
            request = PlanRequest(
                item=self._item,
                ticket_text="",  # the activity reads it fresh
                previous=self._proposal,
                feedback=self._feedback,
                conversation=self._conversation,
                existing=self._stories,
                may_ask=self._rounds < QUESTION_ROUNDS,
            )
            ask = PlanWork(order=self._order, request=request)
        elif self._now.state in _REOPENING and self._reopening and not self._questions:
            work = Activities.review_reopening
            ask = ReopenWork(order=self._order, request=self._reopen_request())
        elif self._proposal and (number := self._busy_with()):
            run = self._tasks[number]
            work = _TASK_WORK[run.now.state]
            if run.now.state is not TaskState.CODING:
                attempts = 10
            ask = TaskWork(
                order=self._order,
                item=self._item,
                task=self._proposal.items[number - 1],
                design=self._proposal.summary,
                run=run,
            )
        else:
            return
        self._agent = asyncio.create_task(
            workflow.execute_activity_method(
                work,
                ask,
                start_to_close_timeout=timedelta(minutes=15),
                heartbeat_timeout=timedelta(seconds=30),
                retry_policy=RetryPolicy(
                    initial_interval=timedelta(seconds=5),
                    backoff_coefficient=4,
                    maximum_interval=timedelta(minutes=2),
                    maximum_attempts=attempts,
                    non_retryable_error_types=["AgentFailed"],
                ),
            )
        )

    async def _planned(self, turn: AgentTurn) -> None:
        self._cost = turn.cost
        if turn.proposal is None:
            self._questions = turn.questions
            await self._move_by_factory(Event.QUESTION_ASKED)
            return
        self._proposal, self._questions, self._rounds = turn.proposal, (), 0
        self._approved, self._tasks = frozenset(), {}  # a new design starts afresh
        epic = self._item.kind is ItemKind.EPIC
        await self._move_by_factory(Event.PLAN_READY if epic else Event.DESIGN_READY)

    async def _reviewed(self, review: ReopenReview) -> None:
        self._questions = review.questions
        self._review = review if review.summary else None
        await self._say("\n".join(self._reopening_lines()), str(workflow.uuid4()))

    async def _agent_failed(self, error: Exception) -> None:
        workflow.logger.error("the agent failed on %s", self._item.jira_key)
        cause = error.cause if isinstance(error, ActivityError) else None
        self._trouble = "The agent failed several times."
        if isinstance(cause, ApplicationError) and cause.type == "AgentFailed":
            self._trouble = cause.message
        if self._now.state in _REOPENING:
            # Reopening stays where it is; the last answer can be given again.
            last, self._reopening = self._reopening[-1], self._reopening[:-1]
            self._questions = last.questions
            text = f"{self._trouble}\nPlease send your answer again later."
            await self._say(text, str(workflow.uuid4()))
            return
        await self._move_by_factory(Event.LIMIT_REACHED)

    def _stop_agent(self) -> None:
        if self._agent:
            self._agent.add_done_callback(lambda task: task.cancelled() or task.exception())
            self._agent.cancel()
            self._agent = None

    # --- tasks ---------------------------------------------------------------------------

    def _busy_with(self) -> int | None:
        """The task that the factory is working on."""
        if self._now.state is not StoryState.IN_DELIVERY:
            return None
        return next((n for n, t in self._tasks.items() if t.now.state in _TASK_WORK), None)

    def _merged(self) -> frozenset[int]:
        return frozenset(n for n, t in self._tasks.items() if t.now.state is TaskState.MERGED)

    async def _next_task(self) -> bool:
        """Starts a task if it is its turn. Until a person has merged one, no other starts."""
        if not self._proposal or self._agent:
            return False
        waiting = {n for n, t in self._tasks.items() if t.now.state is TaskState.QUEUED}
        busy = bool(self._tasks.keys() - waiting - self._merged())
        needs = {t.number: frozenset(t.needs) for t in self._proposal.items}
        number = next_task(needs, waiting, self._merged(), busy)
        if number is None:
            return False
        self._attempts[number] = self._attempts.get(number, 0) + 1
        run = TaskRun(now=self._tasks[number].now, attempt=self._attempts[number])
        self._tasks[number] = run.model_copy(update={"feedback": self._tasks[number].feedback})
        await self._move_task(number, Event.SANDBOX_FREE)
        return True

    async def _move_task(self, number: int, event: Event, cause: Signal | None = None) -> bool:
        run = self._tasks[number]
        after = next_state(run.now, event)
        if after is None:
            return False
        self._tasks[number] = run.model_copy(update={"now": after})
        ok = PermissionDecision(allowed=True, reason=Reason.ALLOWED)
        item = self._item.model_copy(
            update={"kind": ItemKind.TASK, "task": number, "pull_request": run.pull}
        )
        change = self._change(run.now.state, after, event, ok, cause, None, item, run.attempt)
        await self._do(Activities.record, change)
        return True

    async def _task_went_on(self, result: Written | Tested | Opened) -> None:
        number = self._busy_with()
        if number is None:
            return
        run = self._tasks[number]

        def keep(**more: Any) -> None:
            self._tasks[number] = run.model_copy(update=more)

        match result:
            case Written():
                self._cost = result.cost
                keep(base=result.base, change=result.change)
                await self._move_task(number, Event.CODE_READY)
            case Tested(ok=True):
                await self._move_task(number, Event.CHECK_PASSED)
            case Tested():
                keep(failed=run.failed + 1, feedback=result.why)
                await self._move_task(number, Event.CHECK_FAILED)
                if not may_try_again(run.failed + 1):
                    self._trouble = (
                        f"Task {number}: the change was refused {run.failed + 1} times. The last"
                        f" reason:\n{result.why[-1500:]}"
                    )
                    await self._move_by_factory(Event.LIMIT_REACHED)
            case Opened():
                keep(pull=result.number, url=result.url)
                await self._move_task(number, Event.CI_PASSED)
                lines = [
                    f"Task {number} is ready for review: {result.url}",
                    run.change.summary if run.change else "",
                    "The tests passed in the sandbox. I go on when a person has merged it.",
                    self._cost,
                ]
                await self._say("\n".join(x for x in lines if x), str(workflow.uuid4()))

    async def _pull_ended(self, signal: Signal) -> None:
        """A person merged or closed the pull request of a task."""
        number = next(
            (n for n, t in self._tasks.items() if str(t.pull) == signal.source_message_id), None
        )
        if number is None:
            return
        if self._tasks[number].now.state not in {TaskState.AWAITING_REVIEW, TaskState.APPROVED}:
            # Such as while paused. Forget the message, so that it counts when it is sent again.
            self._seen = [one for one in self._seen if one != signal.delivery_id]
            return
        if signal.event is Event.MERGED:
            await self._move_task(number, Event.PR_APPROVED, signal)  # GitHub requires a review
            await self._move_task(number, Event.MERGED, signal)
            await self._do(Activities.look_at_order, self._item.repo)
            text = f"Task {number} is merged."
            total = len(self._proposal.items) if self._proposal else 0
            if len(self._merged()) == total:
                text += " That was the last one. Checking the whole story isn't built yet."
            elif left := set(range(1, total + 1)) - self._approved:
                text += f" Not approved yet: {self._list(frozenset(left))}."
            return await self._say(text, signal.delivery_id)
        await self._move_task(number, Event.PR_CLOSED, signal)
        self._tasks[number] = self._tasks[number].model_copy(
            update={"feedback": "A person closed the earlier pull request without merging it."}
        )
        self._trouble = (
            f"The pull request of task {number} was closed without merging. I can write a new one:"
            " @ai retry"
        )
        await self._move_by_factory(Event.LIMIT_REACHED)

    async def _tasks_follow(self, event: Event, cause: Signal | None) -> None:
        if event not in _WITH_TASKS:
            return
        theirs = _WITH_TASKS[event]
        for number, run in list(self._tasks.items()):
            closed = run.now.state is TaskState.PR_CLOSED
            if run.now.state in CLOSED or (closed and theirs is Event.LIMIT_REACHED):
                continue
            if theirs is Event.RETRY:
                self._tasks[number] = run.model_copy(update={"failed": 0})
            await self._move_task(number, theirs, cause)
        if theirs is Event.CANCEL:
            self._tasks = {n: t for n, t in self._tasks.items() if n in self._merged()}
            self._approved = self._merged()

    def _task_lines(self) -> list[str]:
        return [
            f"Task {n}: {label(t.now.state)} {t.url}".strip()
            for n, t in sorted(self._tasks.items())
        ]

    # --- moving --------------------------------------------------------------------------

    async def _handle(self, signal: Signal) -> None:
        if signal.source is Source.SYSTEM:
            return await self._from_another_ticket(signal)
        if signal.order_changed:
            await self._do(Activities.keep_order, signal)
            if not (signal.event or signal.command or signal.problem):
                return None
        order = self._order_from(signal)
        checked: Checked = await self._do(Access.check, order)
        if not checked.decision.allowed:
            return await self._refuse(signal, checked)
        if signal.problem or signal.event is None:
            return await self._say(self._explain(signal), signal.delivery_id)

        command = signal.command
        if signal.event is Event.CONFIRM:
            target = self._reopen_target()  # exactly what was shown to the person
        else:
            self._direct = checked.direct
            target = StoryState.IN_DELIVERY if checked.direct else StoryState.DESIGNING
        after = next_state(self._now, signal.event, target)
        why = ""
        chosen: tuple[int, ...] | None = None
        if signal.event is Event.CONFIRM and self._now.state in _REOPENING and not self._review:
            after, why = None, "Please answer the questions first."
        elif checked.waits_for:
            after, why = None, f"These must be finished first: {', '.join(checked.waits_for)}."
        elif signal.event is Event.SEND_BACK and not self._item.parent_key:
            after, why = None, "This ticket has no epic to send it back to."
        elif (
            signal.event is Event.APPROVE
            and self._now.state is StoryState.IN_DELIVERY
            and self._proposal is None
        ):
            after, why = None, "This is worked on as a whole, so there are no tasks to approve."
        elif after and after.state is StoryState.IN_DELIVERY and signal.event is Event.APPROVE:
            total = len(self._proposal.items) if self._proposal else 0
            asked = command.tasks if command else ()
            chosen = select_tasks(total, self._approved, self._merged(), asked)
            if chosen is None:
                after = None
                why = (
                    f"Tasks {self._list(self._approved - self._merged())} must be merged first."
                    if self._approved - self._merged()
                    else f"The design has tasks 1 to {total}. Merged: "
                    f"{self._list(self._merged()) or 'none'}."
                )
            elif self._proposal:
                have = self._approved | set(chosen)
                lack = {n for t in self._proposal.items if t.number in chosen for n in t.needs}
                if lack - have:
                    after = None
                    why = f"These tasks need {self._list(frozenset(lack - have))} as well."
        elif signal.event is Event.APPROVE and command and command.tasks:
            after, why = None, "A plan is approved as a whole. Use @ai changes to alter it."
        if after is None:
            refused = PermissionDecision(
                allowed=False,
                reason=Reason.MOVE_NOT_ALLOWED,
                detail=why or f"That isn't possible while this is {label(self._now.state)}.",
            )
            return await self._refuse(signal, Checked(decision=refused, user=checked.user))

        self._stop_agent()
        if signal.event is not Event.ANSWER or self._now.state in _REOPENING:
            # Answering a question adds information; the work stays that of who ordered it.
            self._order = order
        if chosen:
            self._approved |= set(chosen)
        if command and command.verb in {Verb.CHANGES, Verb.SEND_BACK}:
            self._feedback = command.text
            self._rounds = 0
        if signal.event is Event.RETRY:
            self._rounds = 0
        if signal.event is Event.ANSWER and command:
            self._answered(command.text, checked.user)
        elif signal.event is Event.REOPEN:
            self._reopening, self._review = (), None
            self._background = await self._do(Activities.background, self._reopen_request())
            self._questions = questions_for(self._item.kind)
        elif signal.event is Event.CONFIRM and self._review:
            self._feedback = f"Reopened. {self._review.summary}"[:10_000]
            self._conversation = (*self._conversation, *self._reopening)[-20:]
            self._reopening, self._review, self._rounds = (), None, 0
        if after.state is StoryState.IN_DELIVERY and signal.event in _STARTS_WORK:
            self._proposal, self._approved = None, frozenset()
        for number in chosen or ():
            self._tasks[number] = TaskRun(now=Snapshot(state=TaskState.HELD))
        await self._move(after, signal.event, signal=signal, user=checked.user)
        for number in chosen or ():
            await self._move_task(number, Event.APPROVE, signal)

    def _order_from(self, signal: Signal) -> Check:
        """The command, with every other ticket it would change or create."""
        epic = self._item.kind is ItemKind.EPIC
        approving = epic and signal.event is Event.APPROVE
        touches: tuple[str, ...] = ()
        if approving:
            touches = tuple(s.jira_key for s in self._sent_back)
        elif signal.event is Event.SEND_BACK and self._item.parent_key:
            touches = (self._item.parent_key,)
        elif signal.event is Event.CONFIRM and self._item.parent_key:
            if self._reopen_target() is StoryState.SENT_BACK:
                touches = (self._item.parent_key,)
        return Check(signal=signal, state=self._now.state, touches=touches, creates=approving)

    def _answered(self, text: str, user: UserRef | None) -> None:
        who = user.display_name if user else "someone"
        one = Exchange(questions=self._questions, answer=text, answered_by=who)
        self._questions = ()
        if self._now.state in _REOPENING:
            self._reopening, self._review = (*self._reopening, one)[-20:], None
        else:
            self._conversation = (*self._conversation, one)[-20:]
            self._rounds += 1

    def _reopen_request(self) -> ReopenRequest:
        return ReopenRequest(
            item=self._item,
            ticket_text="",  # the activity reads it fresh
            background=self._background,
            conversation=self._reopening,
            previous=self._proposal,
        )

    def _reopen_target(self) -> State | None:
        if self._review is None:
            return None
        return reopen_at(
            self._item.kind,
            self._review.go_on,
            has_design=self._proposal is not None,
            has_epic=self._item.parent_key is not None,
            direct=self._direct,
        )

    async def _from_another_ticket(self, signal: Signal) -> None:
        if signal.event is None:
            return
        after = next_state(self._now, signal.event)
        if signal.event in {Event.MERGED, Event.PR_CLOSED}:
            return await self._pull_ended(signal)
        if signal.command:
            self._feedback = signal.command.text
        if signal.event is Event.STORY_SENT_BACK and signal.source_message_id:
            back = self._item.model_copy(
                update={
                    "kind": ItemKind.STORY,
                    "jira_key": signal.source_message_id,
                    "parent_key": self._item.jira_key,
                }
            )
            if back not in self._sent_back:
                self._sent_back.append(back)
        if after is None:
            if signal.event is Event.STORY_SENT_BACK:
                choices = "  |  ".join(replies_for(self._now.state))
                await self._say(
                    f"{signal.source_message_id} was sent back to this epic, which is"
                    f" {label(self._now.state)}. It waits until the epic is planned again.\n"
                    f"You can write: {choices}",
                    signal.delivery_id,
                )
            return
        self._stop_agent()
        if signal.event is Event.STORY_SENT_BACK:
            self._order = Check(signal=signal, state=self._now.state)
        await self._move(after, signal.event, signal=signal)

    async def _move_by_factory(self, event: Event) -> None:
        after = next_state(self._now, event)
        if after is None:  # cannot happen while the diagram is complete
            raise RuntimeError(f"no move for {event} from {self._now.state}")
        await self._move(after, event)

    async def _move(
        self,
        after: Snapshot,
        event: Event,
        *,
        signal: Signal | None = None,
        user: UserRef | None = None,
    ) -> None:
        before, self._now = self._now, after
        waits = after.state in WAITS_FOR_PERSON or after.state in _EXPIRED
        self._deadline = workflow.now() + WAIT_LIMIT if waits else None
        ok = PermissionDecision(allowed=True, reason=Reason.ALLOWED)
        change = self._change(before.state, after, event, ok, signal, user)
        await self._do(Activities.record, change)
        await self._tasks_follow(event, signal)
        cancelled = after.state in _CANCELLED or before.state in _CANCELLED
        if cancelled or (self._tasks and event in _WITH_TASKS):
            # Cancelled work blocks nothing, so others may be free to merge now, or not any more.
            # And something may have been merged while this was paused.
            await self._do(Activities.look_at_order, self._item.repo)
        await self._after(event, signal, user, str(change.event_id))

    async def _after(
        self, event: Event, signal: Signal | None, user: UserRef | None, move_id: str
    ) -> None:
        """What each arrival means for Jira."""
        key, state = self._item.jira_key, self._now.state
        if state in _ANSWERED:
            return  # the next move follows at once and says so
        by = f" by {user.display_name}" if user else ""
        lines = [f"Now: {label(state)}{by}."]

        if event in {Event.START, Event.CONFIRM} and state in {
            StoryState.DESIGNING,
            StoryState.IN_DELIVERY,
        }:
            await self._do(Activities.labels, Labels(key=key, remove="ai", add="ai-routed"))
        if state in _REOPENING:
            lines += self._reopening_lines()
        if state in _QUESTION:
            lines.append("I need an answer before I can go on:")
            lines += self._numbered(self._questions)
        if event is Event.LIMIT_REACHED and self._trouble:
            lines.append(self._trouble)
        if event is Event.PLAN_REVISED:
            lines.append(self._feedback)
        if state in _AGENT_WORKS:
            lines.append("I've picked this up and will reply here when there is something to read.")
        if state in _APPROVING and self._proposal:
            lines.append(self._proposal.summary)
            for task in self._proposal.items:
                revised = f" (revises {task.existing})" if task.existing else ""
                needs = f" (after {self._list(frozenset(task.needs))})" if task.needs else ""
                lines.append(f"{task.number}. {task.title}{revised}{needs}")
                if task.detail:
                    lines.append(task.detail)
        if state is StoryState.IN_DELIVERY:
            if self._proposal:
                lines.append(f"Approved tasks: {self._list(self._approved)}.")
                lines.append("I work on one at a time and open a pull request for each.")
            else:
                lines.append("This is worked on as a whole, without splitting it into tasks.")
                lines.append("I can't write code for a whole story yet, so it waits here.")
            if event in _STARTS_WORK | {Event.APPROVE}:
                branch: Branch = await self._do(Activities.open_branch, self._item)
                lines.append(f"Branch: {branch.name}. It is merged into {branch.base}.")
        if state is EpicState.STORIES_CREATED and event is Event.APPROVE:
            lines += await self._stories_after_approval(signal)
        if state is StoryState.SENT_BACK:
            await self._tell_epic(signal)
            await self._do(Activities.labels, Labels(key=key, remove="ai-routed"))
            lines.append(f"{self._item.parent_key} will be planned again with your reason.")
        if self._cost and state in _APPROVING | _QUESTION:
            lines.append(self._cost)
        if state not in CLOSED and state not in _AGENT_WORKS and state not in _REOPENING:
            lines.append("You can write: " + "  |  ".join(replies_for(state)))
        await self._say("\n".join(lines), move_id)

    def _reopening_lines(self) -> list[str]:
        if self._review:
            target = self._reopen_target()
            return [
                self._review.summary,
                f"It would go on at: {label(target)}." if target else "",
                "Nothing starts until you confirm.",
                "You can write: @ai confirm  |  @ai answer <a correction>  |  @ai cancel",
            ]
        if not self._questions:
            return ["Thank you. I'm reading your answer."]
        first = [self._background] if not self._reopening else ["Some of it is still unclear:"]
        return [
            *first,
            *self._numbered(self._questions),
            "Please answer in one comment: @ai answer <your answers>  |  @ai cancel",
        ]

    async def _stories_after_approval(self, signal: Signal | None) -> list[str]:
        if self._proposal is None:
            return []
        made: list[str] = []
        feature = self._proposal.into_features
        new_numbers = [d.number for d in self._proposal.items if not d.existing]
        for draft in self._proposal.items:
            if draft.existing:
                continue
            story = NewStory(
                parent=self._item,
                title=draft.title,
                detail=draft.detail,
                dedupe_key=f"{self._item.jira_key}:{self._proposal.version}:{draft.number}",
                feature=feature,
            )
            made.append(await self._do(Activities.create_story, story))
            new = ExistingStory(key=made[-1], title=draft.title, is_feature=feature)
            self._stories = (*self._stories, new)
        numbers: dict[int, str] = dict(zip(new_numbers, made, strict=True))
        numbers |= {d.number: d.existing for d in self._proposal.items if d.existing}
        order = {
            numbers[d.number]: tuple(numbers[n] for n in d.needs) for d in self._proposal.items
        }
        await self._do(Activities.set_order, SetOrder(repo=self._item.repo, needs=order))
        lines = []
        if made:
            lines.append(
                f"Features created: {', '.join(made)}. Start each by writing in it: @ai start"
                if feature
                else f"Stories created: {', '.join(made)}. An architect starts each with: ai"
            )
        lines += [f"{k} can be finished only after {', '.join(v)}." for k, v in order.items() if v]
        back, self._sent_back = self._sent_back, []
        plans = {d.existing: d for d in self._proposal.items if d.existing}
        for item in back:
            plan = plans.get(item.jira_key)
            text = f"{plan.title}\n{plan.detail}" if plan else "The new plan leaves this story out."
            revised = Command(verb=Verb.CHANGES, text=f"The revised plan says: {text}"[:10_000])
            await self._notify(item, Event.PLAN_REVISED, signal, revised)
        if back:
            lines.append(f"The revised plan was sent to {', '.join(s.jira_key for s in back)}.")
        return lines

    async def _tell_epic(self, signal: Signal | None) -> None:
        if not self._item.parent_key:
            return
        epic = self._item.model_copy(
            update={"kind": ItemKind.EPIC, "jira_key": self._item.parent_key, "parent_key": None}
        )
        why = Command(verb=Verb.SEND_BACK, text=f"{self._item.jira_key}: {self._feedback}"[:10_000])
        await self._notify(epic, Event.STORY_SENT_BACK, signal, why)

    async def _notify(
        self, item: ItemRef, event: Event, cause: Signal | None, command: Command | None = None
    ) -> None:
        one = workflow.uuid4()
        await self._do(
            Activities.notify,
            Signal(
                delivery_id=str(one),
                correlation_id=cause.correlation_id if cause else one,
                item=item,
                event=event,
                command=command,
                source=Source.SYSTEM,
                source_message_id=self._item.jira_key,
                actor_account_id=cause.actor_account_id if cause else None,
            ),
        )

    # --- telling and recording -----------------------------------------------------------

    async def _refuse(self, signal: Signal, checked: Checked) -> None:
        if signal.event:
            await self._do(
                Activities.record,
                self._change(
                    self._now.state, self._now, signal.event, checked.decision, signal, checked.user
                ),
            )
        text = f"Not done. {checked.decision.detail}"
        if checked.decision.reason is Reason.MOVE_NOT_ALLOWED:
            text += "\nYou can write: " + "  |  ".join(replies_for(self._now.state))
        await self._say(text, signal.delivery_id)

    def _explain(self, signal: Signal) -> str:
        if signal.problem is ParseProblem.WRONG_WAY_TO_START:
            epic = self._item.kind is ItemKind.EPIC
            start = "by writing: @ai start" if epic else "by adding the label: ai"
            return f"This kind of ticket is started {start}"
        text = _PROBLEMS.get(signal.problem, "") if signal.problem else ""
        if not text and signal.command and signal.command.verb is Verb.MESSAGE:
            text = "I can't answer free questions on tickets yet."
        choices = "  |  ".join(replies_for(self._now.state))
        now = "\n".join([f"Now: {label(self._now.state)}. {self._cost}", *self._task_lines()])
        return f"{text}\n{now}\nYou can write: {choices}".strip()

    def _change(
        self,
        before: State,
        after: Snapshot,
        event: Event,
        decision: PermissionDecision,
        signal: Signal | None,
        user: UserRef | None,
        task: ItemRef | None = None,
        attempt: int = 1,
    ) -> StateChange:
        info = workflow.info()
        event_id = workflow.uuid4()
        approving = event is Event.APPROVE and decision.allowed and self._proposal
        return StateChange(
            event_id=event_id,
            correlation_id=signal.correlation_id if signal else event_id,
            occurred_at=workflow.now(),
            item=task or self._item,
            attempt=max(attempt, 1),
            from_state=before,
            to_state=after.state,
            resume_stack=after.resume_stack,
            trigger=event,
            command=signal.command if signal else None,
            source=signal.source if signal else Source.SYSTEM,
            source_message_id=signal.source_message_id if signal else None,
            invoked_by=user,
            performed_by=_FACTORY,
            decision=decision,
            approved_version=self._proposal.version if approving and self._proposal else None,
            workflow_id=info.workflow_id,
            run_id=info.run_id,
        )

    async def _say(self, text: str, dedupe_key: str) -> None:
        reply = Reply(key=self._item.jira_key, text=text, dedupe_key=dedupe_key)
        await self._do(Activities.reply, reply)

    def _do(self, method: Any, argument: Any) -> Awaitable[Any]:
        # No attempt limit: Jira or the database being down only delays a ticket.
        return workflow.execute_activity_method(
            method,
            argument,
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=RetryPolicy(maximum_interval=timedelta(minutes=1)),
        )

    @staticmethod
    def _numbered(questions: tuple[str, ...]) -> list[str]:
        return [f"{n}. {q}" for n, q in enumerate(questions, 1)]

    @staticmethod
    def _list(numbers: frozenset[int]) -> str:
        return ", ".join(str(n) for n in sorted(numbers))

    def _carry(self) -> Carry:
        return Carry(
            now=self._now,
            order=self._order,
            saved_at=workflow.now(),
            deadline=self._deadline,
            proposal=self._proposal,
            feedback=self._feedback,
            questions=self._questions,
            conversation=self._conversation,
            rounds=self._rounds,
            direct=self._direct,
            cost=self._cost,
            reopening=self._reopening,
            background=self._background,
            review=self._review,
            approved=self._approved,
            tasks=self._tasks,
            attempts=self._attempts,
            stories=self._stories,
            sent_back=tuple(self._sent_back),
            seen=tuple(self._seen),
            waiting=tuple(self._queue),
        )

    def _restore(self, carry: Carry) -> None:
        self._now, self._deadline, self._order = carry.now, carry.deadline, carry.order
        self._proposal, self._feedback = carry.proposal, carry.feedback
        self._questions, self._conversation = carry.questions, carry.conversation
        self._rounds, self._reopening = carry.rounds, carry.reopening
        self._direct, self._cost = carry.direct, carry.cost
        self._background, self._review = carry.background, carry.review
        self._approved, self._stories = carry.approved, carry.stories
        self._sent_back = list(carry.sent_back)
        self._tasks, self._attempts = dict(carry.tasks), dict(carry.attempts)
        # Signals can arrive before this runs. Drop those the last run already handled.
        self._queue = [
            *carry.waiting,
            *(s for s in self._queue if s.delivery_id not in carry.seen),
        ]
        self._seen = [*carry.seen, *self._seen][-500:]

    def _forget(self) -> None:
        """After 30 days the context is gone. The stories that exist in Jira are not."""
        self._proposal, self._feedback, self._rounds = None, "", 0
        self._questions, self._conversation, self._approved = (), (), frozenset()
        self._tasks = {}
