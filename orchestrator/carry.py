"""What a ticket takes along when its workflow is trimmed, ends, or starts again."""

from pydantic import AwareDatetime

from contracts.models import (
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
    stories: tuple[ExistingStory, ...] = ()
    sent_back: tuple[ItemRef, ...] = ()
    seen: tuple[str, ...] = ()
    waiting: tuple[Signal, ...] = ()
