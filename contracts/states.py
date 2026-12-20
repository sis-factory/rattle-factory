"""Every state in the approved diagram, and every move allowed between them.

The numbers match the state diagram. Epics, stories and tasks have separate state types,
so a story can never be recorded in a task's state.
"""

from enum import StrEnum


class ItemKind(StrEnum):
    EPIC = "epic"
    STORY = "story"  # also a task or bug that a person labelled without a parent story
    TASK = "task"  # a task the factory created from an approved design


class EpicState(StrEnum):
    NEW = "epic.new"
    DRAFTING_PLAN = "epic.drafting_plan"
    PLAN_TO_APPROVE = "epic.plan_to_approve"
    STORIES_CREATED = "epic.stories_created"
    QUESTION_OPEN = "epic.question_open"
    ANSWERED = "epic.answered"
    TO_ACCEPT = "epic.to_accept"
    DONE = "epic.done"
    PAUSED = "epic.paused"
    NEEDS_HELP = "epic.needs_help"
    EXPIRED = "epic.expired"
    CANCELLED = "epic.cancelled"
    REOPENING = "epic.reopening"


class StoryState(StrEnum):
    WAITING = "story.waiting"
    DESIGNING = "story.designing"
    QUESTION_OPEN = "story.question_open"
    ANSWERED = "story.answered"
    TASKS_TO_APPROVE = "story.tasks_to_approve"
    IN_DELIVERY = "story.in_delivery"
    CHECKING = "story.checking"
    TO_ACCEPT = "story.to_accept"
    DONE = "story.done"
    PAUSED = "story.paused"
    NEEDS_HELP = "story.needs_help"
    EXPIRED = "story.expired"
    CANCELLED = "story.cancelled"
    SENT_BACK = "story.sent_back"
    REOPENING = "story.reopening"


class TaskState(StrEnum):
    QUESTION_OPEN = "task.question_open"
    ANSWERED = "task.answered"
    HELD = "task.held"
    QUEUED = "task.queued"
    CODING = "task.coding"
    CHECKING = "task.checking"
    CI_RUNNING = "task.ci_running"
    AWAITING_REVIEW = "task.awaiting_review"
    ANSWERING = "task.answering"
    FIX_REQUESTED = "task.fix_requested"
    CORRECTING = "task.correcting"
    UPDATING_BRANCH = "task.updating_branch"
    APPROVED = "task.approved"
    MERGED = "task.merged"
    PR_CLOSED = "task.pr_closed"
    REOPENED_AFTER_MERGE = "task.reopened_after_merge"
    PAUSED = "task.paused"
    NEEDS_HELP = "task.needs_help"
    EXPIRED = "task.expired"
    CANCELLED = "task.cancelled"
    REOPENING = "task.reopening"


type State = EpicState | StoryState | TaskState

E, S, T = EpicState, StoryState, TaskState

# Numbers shown in the diagram. EpicState.NEW is the only state without one: it is the
# ticket before anyone writes "@ai start".
NUMBERS: dict[State, int] = {
    E.DRAFTING_PLAN: 0, E.PLAN_TO_APPROVE: 1, E.STORIES_CREATED: 2,
    S.WAITING: 3, S.DESIGNING: 4,
    E.QUESTION_OPEN: 5, S.QUESTION_OPEN: 5, T.QUESTION_OPEN: 5,
    E.ANSWERED: 6, S.ANSWERED: 6, T.ANSWERED: 6,
    S.TASKS_TO_APPROVE: 7, S.IN_DELIVERY: 8,
    T.HELD: 9, T.QUEUED: 10, T.CODING: 11, T.CHECKING: 12, T.CI_RUNNING: 13,
    T.AWAITING_REVIEW: 14, T.ANSWERING: 15, T.FIX_REQUESTED: 16, T.CORRECTING: 17,
    T.UPDATING_BRANCH: 18, T.APPROVED: 19, T.MERGED: 20, T.PR_CLOSED: 21,
    T.REOPENED_AFTER_MERGE: 22,
    S.CHECKING: 23, S.TO_ACCEPT: 24, S.DONE: 25, E.TO_ACCEPT: 26, E.DONE: 27,
    E.PAUSED: 28, S.PAUSED: 28, T.PAUSED: 28,
    E.NEEDS_HELP: 29, S.NEEDS_HELP: 29, T.NEEDS_HELP: 29,
    E.EXPIRED: 30, S.EXPIRED: 30, T.EXPIRED: 30,
    E.CANCELLED: 31, S.CANCELLED: 31, T.CANCELLED: 31,
    S.SENT_BACK: 32,
    E.REOPENING: 33, S.REOPENING: 33, T.REOPENING: 33,
}  # fmt: skip


class Event(StrEnum):
    """What can happen to an item. People cause some; agents, checks and timers the rest."""

    # People
    START = "start"
    APPROVE = "approve"
    CHANGES = "changes"
    REJECT = "reject"
    SEND_BACK = "send_back"
    ANSWER = "answer"
    ASK = "ask"
    CHANGE_CODE = "change_code"
    ACCEPT = "accept"
    STOP = "stop"
    RESUME = "resume"
    RETRY = "retry"
    RESTART = "restart"
    REDESIGN = "redesign"
    CANCEL = "cancel"
    REOPEN = "reopen"
    CONFIRM = "confirm"
    MERGED = "merged"
    PR_APPROVED = "pr_approved"
    PR_CLOSED = "pr_closed"
    CODE_PUSHED = "code_pushed"
    MERGE_REVERTED = "merge_reverted"
    # The factory
    PLAN_READY = "plan_ready"
    DESIGN_READY = "design_ready"
    QUESTION_ASKED = "question_asked"
    CONTEXT_RESTORED = "context_restored"
    SANDBOX_FREE = "sandbox_free"
    CODE_READY = "code_ready"
    CHECK_PASSED = "check_passed"
    CHECK_FAILED = "check_failed"
    CI_PASSED = "ci_passed"
    CI_FAILED = "ci_failed"
    CORRECTION_CLEAR = "correction_clear"
    CORRECTION_CHECK_FAILED = "correction_check_failed"
    BEYOND_DESIGN = "beyond_design"
    REPLY_POSTED = "reply_posted"
    CONFLICT = "conflict"
    CONFLICT_RESOLVED = "conflict_resolved"
    TASKS_FINISHED = "tasks_finished"
    STORIES_FINISHED = "stories_finished"
    STORY_SENT_BACK = "story_sent_back"
    PLAN_REVISED = "plan_revised"
    LIMIT_REACHED = "limit_reached"
    TIMED_OUT = "timed_out"


Moves = dict[tuple[State, Event], frozenset[State]]


def _m(*rows: tuple[State, Event, State | tuple[State, ...]]) -> Moves:
    return {(a, ev): frozenset(b if isinstance(b, tuple) else (b,)) for a, ev, b in rows}


_EPIC = _m(
    (E.NEW, Event.START, E.DRAFTING_PLAN),
    (E.DRAFTING_PLAN, Event.PLAN_READY, E.PLAN_TO_APPROVE),
    (E.PLAN_TO_APPROVE, Event.CHANGES, E.DRAFTING_PLAN),
    (E.PLAN_TO_APPROVE, Event.REJECT, E.CANCELLED),
    (E.PLAN_TO_APPROVE, Event.APPROVE, E.STORIES_CREATED),
    (E.STORIES_CREATED, Event.STORIES_FINISHED, E.TO_ACCEPT),
    (E.TO_ACCEPT, Event.CHANGES, E.DRAFTING_PLAN),
    (E.TO_ACCEPT, Event.ACCEPT, E.DONE),
    # A story can be sent back while the epic is being planned, approved or delivered.
    (E.DRAFTING_PLAN, Event.STORY_SENT_BACK, E.DRAFTING_PLAN),
    (E.PLAN_TO_APPROVE, Event.STORY_SENT_BACK, E.DRAFTING_PLAN),
    (E.STORIES_CREATED, Event.STORY_SENT_BACK, E.DRAFTING_PLAN),
    (E.REOPENING, Event.CONFIRM, E.DRAFTING_PLAN),
    (E.REOPENING, Event.ANSWER, E.REOPENING),  # recorded, but nothing starts
)

_STORY = _m(
    # Straight to delivery where the team doesn't split stories into tasks.
    (S.WAITING, Event.START, (S.DESIGNING, S.IN_DELIVERY)),
    (S.WAITING, Event.SEND_BACK, S.SENT_BACK),
    (S.DESIGNING, Event.DESIGN_READY, S.TASKS_TO_APPROVE),
    (S.TASKS_TO_APPROVE, Event.CHANGES, S.DESIGNING),
    (S.TASKS_TO_APPROVE, Event.REJECT, S.CANCELLED),
    (S.TASKS_TO_APPROVE, Event.SEND_BACK, S.SENT_BACK),
    (S.TASKS_TO_APPROVE, Event.APPROVE, S.IN_DELIVERY),
    # Approving the next batch, or sending the held tasks back, while others are delivered.
    (S.IN_DELIVERY, Event.APPROVE, S.IN_DELIVERY),
    (S.IN_DELIVERY, Event.SEND_BACK, S.SENT_BACK),
    (S.IN_DELIVERY, Event.BEYOND_DESIGN, S.TASKS_TO_APPROVE),
    (S.IN_DELIVERY, Event.REDESIGN, S.DESIGNING),
    (S.IN_DELIVERY, Event.TASKS_FINISHED, S.CHECKING),
    (S.CHECKING, Event.CHECK_FAILED, S.TASKS_TO_APPROVE),
    (S.CHECKING, Event.CHECK_PASSED, S.TO_ACCEPT),
    (S.TO_ACCEPT, Event.CHANGES, (S.DESIGNING, S.IN_DELIVERY)),
    (S.TO_ACCEPT, Event.ACCEPT, S.DONE),
    (S.SENT_BACK, Event.PLAN_REVISED, S.WAITING),
    (S.REOPENING, Event.ANSWER, S.REOPENING),
    (S.REOPENING, Event.CONFIRM, (S.SENT_BACK, S.DESIGNING, S.TASKS_TO_APPROVE, S.IN_DELIVERY)),
)

_TASK = _m(
    (T.HELD, Event.APPROVE, T.QUEUED),
    (T.QUEUED, Event.SANDBOX_FREE, T.CODING),
    (T.CODING, Event.CODE_READY, T.CHECKING),
    (T.CHECKING, Event.CHECK_FAILED, T.CODING),
    (T.CHECKING, Event.CORRECTION_CHECK_FAILED, T.CORRECTING),
    (T.CHECKING, Event.CHECK_PASSED, T.CI_RUNNING),
    (T.CI_RUNNING, Event.CI_FAILED, T.CODING),
    (T.CI_RUNNING, Event.CORRECTION_CHECK_FAILED, T.CORRECTING),
    (T.CI_RUNNING, Event.CI_PASSED, T.AWAITING_REVIEW),
    (T.AWAITING_REVIEW, Event.ASK, T.ANSWERING),
    (T.AWAITING_REVIEW, Event.CHANGE_CODE, T.FIX_REQUESTED),
    (T.AWAITING_REVIEW, Event.CODE_PUSHED, T.CI_RUNNING),
    (T.AWAITING_REVIEW, Event.CONFLICT, T.UPDATING_BRANCH),
    (T.AWAITING_REVIEW, Event.PR_APPROVED, T.APPROVED),
    (T.AWAITING_REVIEW, Event.PR_CLOSED, T.PR_CLOSED),
    (T.ANSWERING, Event.REPLY_POSTED, (T.AWAITING_REVIEW, T.APPROVED)),
    (T.FIX_REQUESTED, Event.CORRECTION_CLEAR, T.CORRECTING),
    (T.FIX_REQUESTED, Event.BEYOND_DESIGN, T.HELD),
    (T.CORRECTING, Event.CODE_READY, T.CHECKING),
    (T.UPDATING_BRANCH, Event.CONFLICT_RESOLVED, T.CI_RUNNING),
    (T.APPROVED, Event.CODE_PUSHED, T.CI_RUNNING),
    (T.APPROVED, Event.ASK, T.ANSWERING),
    (T.APPROVED, Event.CHANGE_CODE, T.FIX_REQUESTED),
    (T.APPROVED, Event.CONFLICT, T.UPDATING_BRANCH),
    (T.APPROVED, Event.PR_CLOSED, T.PR_CLOSED),
    (T.APPROVED, Event.MERGED, T.MERGED),
    (T.MERGED, Event.MERGE_REVERTED, T.REOPENED_AFTER_MERGE),
    (T.PR_CLOSED, Event.RETRY, T.QUEUED),
    (T.PR_CLOSED, Event.REDESIGN, T.HELD),
    (T.REOPENED_AFTER_MERGE, Event.CHANGE_CODE, T.QUEUED),
    (T.NEEDS_HELP, Event.CODE_PUSHED, T.CI_RUNNING),
    (T.REOPENING, Event.ANSWER, T.REOPENING),
    (T.REOPENING, Event.CONFIRM, (T.QUEUED, T.HELD)),
)

# States in which an agent may stop and ask a person something.
CAN_ASK: frozenset[State] = frozenset(
    {E.DRAFTING_PLAN, S.DESIGNING, T.CODING, T.FIX_REQUESTED, T.UPDATING_BRANCH}
)
# Finished states. Nothing can pause, cancel or expire them.
CLOSED: frozenset[State] = frozenset(
    {E.DONE, S.DONE, T.MERGED, E.CANCELLED, S.CANCELLED, T.CANCELLED}
)
# States that wait for a person and expire after 30 days. A waiting story (3) never does.
WAITS_FOR_PERSON: frozenset[State] = frozenset(
    {
        E.PLAN_TO_APPROVE, E.TO_ACCEPT, S.TASKS_TO_APPROVE, S.TO_ACCEPT,
        T.HELD, T.AWAITING_REVIEW, T.APPROVED, T.PR_CLOSED, T.REOPENED_AFTER_MERGE,
        *(c.QUESTION_OPEN for c in (E, S, T)),
        *(c.PAUSED for c in (E, S, T)),
        *(c.NEEDS_HELP for c in (E, S, T)),
        *(c.REOPENING for c in (E, S, T)),
    }
)  # fmt: skip
_NOT_STARTED: frozenset[State] = frozenset({E.NEW, S.WAITING})


def _shared(c: type[EpicState] | type[StoryState] | type[TaskState]) -> Moves:
    """Questions, pausing, help, expiry, cancelling and reopening work the same everywhere."""
    moves: Moves = {}
    states: list[State] = list(c)
    for s in states:
        if s in CAN_ASK:
            moves[s, Event.QUESTION_ASKED] = frozenset({c.QUESTION_OPEN})
        if s in CLOSED:
            continue
        if s is not EpicState.NEW:
            moves[s, Event.CANCEL] = frozenset({c.CANCELLED})
        if s in WAITS_FOR_PERSON:
            moves[s, Event.TIMED_OUT] = frozenset({c.EXPIRED})
        if s in _NOT_STARTED or s in {c.PAUSED, c.EXPIRED, c.NEEDS_HELP, c.REOPENING}:
            continue
        moves[s, Event.STOP] = frozenset({c.PAUSED})
        moves[s, Event.LIMIT_REACHED] = frozenset({c.NEEDS_HELP})
    active = frozenset(
        s for s in states if s not in CLOSED | _NOT_STARTED
        and s not in {c.PAUSED, c.EXPIRED, c.NEEDS_HELP, c.REOPENING}
    )  # fmt: skip
    moves[c.QUESTION_OPEN, Event.ANSWER] = frozenset({c.ANSWERED})
    moves[c.ANSWERED, Event.CONTEXT_RESTORED] = frozenset(s for s in states if s in CAN_ASK)
    moves[c.PAUSED, Event.RESUME] = active
    moves[c.NEEDS_HELP, Event.RETRY] = active
    moves[c.EXPIRED, Event.RESTART] = active | {c.PAUSED, c.NEEDS_HELP, c.REOPENING}
    moves[c.CANCELLED, Event.REOPEN] = frozenset({c.REOPENING})
    return moves


MOVES: Moves = {
    **_shared(EpicState), **_shared(StoryState), **_shared(TaskState), **_EPIC, **_STORY, **_TASK,
}  # fmt: skip

# Moves that leave a state and must remember where to come back to.
REMEMBERS: frozenset[Event] = frozenset(
    {Event.QUESTION_ASKED, Event.STOP, Event.LIMIT_REACHED, Event.TIMED_OUT, Event.ASK}
)


def kind_of(state: State) -> ItemKind:
    return ItemKind(state.value.split(".", 1)[0])
