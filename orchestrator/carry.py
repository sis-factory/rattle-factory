"""What a ticket takes along when its workflow is trimmed, ends, or starts again."""

from pydantic import AwareDatetime

from contracts.models import (
    CodeChange,
    Exchange,
    ExistingStory,
    ItemRef,
    Model,
    Proposal,
    ReopenReview,
    Signal,
    Snapshot,
)
from contracts.states import EpicState, StoryState, TaskState


class Check(Model):
    """One command by one person, and everything it would touch."""

    signal: Signal
    state: EpicState | StoryState | TaskState
    touches: tuple[str, ...] = ()  # other tickets it changes
    creates: bool = False  # whether it creates tickets


class TaskRun(Model):
    """One approved task on its way to being merged."""

    now: Snapshot
    attempt: int = 0  # each has its own branch and pull request
    failed: int = 0  # changes of this attempt that were refused or failed the tests
    base: str = ""  # the commit the change was written for
    change: CodeChange | None = None
    feedback: str = ""
    pull: int | None = None
    url: str = ""


class Carry(Model):
    now: Snapshot
    order: Check | None = None  # the command the current work is done for
    saved_at: AwareDatetime
    deadline: AwareDatetime | None = None
    proposal: Proposal | None = None
    feedback: str = ""
    questions: tuple[str, ...] = ()
    conversation: tuple[Exchange, ...] = ()
    rounds: int = 0
    direct: bool = False
    cost: str = ""
    reopening: tuple[Exchange, ...] = ()
    background: str = ""
    review: ReopenReview | None = None
    approved: frozenset[int] = frozenset()
    tasks: dict[int, TaskRun] = {}
    attempts: dict[int, int] = {}
    stories: tuple[ExistingStory, ...] = ()
    sent_back: tuple[ItemRef, ...] = ()
    seen: tuple[str, ...] = ()
    waiting: tuple[Signal, ...] = ()
