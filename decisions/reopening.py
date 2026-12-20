"""Reopening cancelled work. Pure: which questions must be asked, and where it may go on."""

from contracts.models import Continue
from contracts.states import EpicState, ItemKind, State, StoryState


def questions_for(kind: ItemKind) -> tuple[str, ...]:
    """Always asked, whatever an agent thinks of them."""
    plan = "plan" if kind is ItemKind.EPIC else "design"
    parts = "stories" if kind is ItemKind.EPIC else "tasks"
    return (
        "Why is it being reopened, and is the reason it was cancelled resolved?",
        "Is the requirement still the same? If not, what changed?",
        "What should be done differently this time?",
        f"Is the earlier {plan} still right, or should it start clean?",
        f"Does anything else depend on it or block it now, and which {parts} should come back?",
    )


def reopen_at(
    kind: ItemKind, wanted: Continue, *, has_design: bool, has_epic: bool, direct: bool = False
) -> State:
    """The safe place to go on. Anything that isn't possible becomes planning again.

    ``direct`` means that the team works on stories without splitting them into tasks.
    """
    if kind is ItemKind.EPIC:
        return EpicState.DRAFTING_PLAN
    if wanted is Continue.KEEP_DESIGN and has_design:
        return StoryState.TASKS_TO_APPROVE
    if wanted is Continue.SEND_BACK and has_epic:
        return StoryState.SENT_BACK
    return StoryState.IN_DELIVERY if direct else StoryState.DESIGNING
