"""Asks the proven Rattle rules the same question as the Python rules, and joins the answers. Pure.

An action needs a yes from both. The Rattle side is in rattle/permissions/src/main.rt.
"""

from contracts.models import AccessFacts, PermissionDecision, Reason, Role
from contracts.states import EpicState, Event, State, StoryState, TaskState

# The letters that Rattle knows. Any other event gets the one that no person may cause.
_EVENTS: dict[Event | None, str] = {
    None: "a",
    Event.START: "b",
    Event.APPROVE: "c",
    Event.CHANGES: "d",
    Event.REJECT: "e",
    Event.SEND_BACK: "f",
    Event.ANSWER: "g",
    Event.ASK: "h",
    Event.CHANGE_CODE: "i",
    Event.ACCEPT: "j",
    Event.STOP: "k",
    Event.RESUME: "l",
    Event.RETRY: "m",
    Event.RESTART: "n",
    Event.REDESIGN: "o",
    Event.CANCEL: "p",
    Event.REOPEN: "q",
    Event.CONFIRM: "r",
    Event.STORY_SENT_BACK: "s",
}
_FACTORY_EVENT = "t"
_KINDS = {EpicState: "e", StoryState: "s", TaskState: "t"}
_STAGES: dict[State, str] = {
    EpicState.REOPENING: "r",
    StoryState.REOPENING: "r",
    TaskState.REOPENING: "r",
    StoryState.TO_ACCEPT: "a",
}
_OTHER_STAGE = "o"

ANSWERS = {
    "0": Reason.ALLOWED,
    "1": Reason.ACCOUNT_NOT_LINKED,
    "2": Reason.ACCOUNT_DISABLED,
    "3": Reason.MISSING_ROLE,
    "4": Reason.JIRA_NOT_LINKED,
    "5": Reason.NO_TICKET_ACCESS,
    "6": Reason.NO_REPO_ACCESS,
    "7": Reason.SERVICE_ACCOUNT_DENIED,
}


def question(facts: AccessFacts, state: State, event: Event | None, *, direct: bool) -> str:
    """13 times 0 or 1, then a letter each for the kind of ticket, its stage and the event."""
    bits = (
        facts.linked,
        facts.enabled,
        Role.DEVELOPER in facts.roles,
        Role.ARCHITECT in facts.roles,
        Role.PRODUCT_OWNER in facts.roles,
        Role.ADMIN in facts.roles,
        facts.jira_linked,
        facts.can_edit_ticket,
        facts.can_touch_related,
        facts.can_read_repo,
        facts.can_write_repo,
        facts.service_account_can_edit_ticket,
        direct,
    )
    return (
        "".join("1" if bit else "0" for bit in bits)
        + _KINDS[type(state)]
        + _STAGES.get(state, _OTHER_STAGE)
        + _EVENTS.get(event, _FACTORY_EVENT)
    )


def both(python: PermissionDecision, rattle: Reason | None) -> PermissionDecision:
    """``None`` means that the Rattle rules gave no answer that can be trusted."""
    if python.reason is rattle:
        return python
    if rattle is not None:
        return PermissionDecision(
            allowed=False,
            reason=Reason.DECIDERS_DISAGREE,
            detail="The factory's two permission checks disagree, so nothing was done. This is a"
            " fault in the factory. Please tell an admin.",
        )
    if not python.allowed:
        return python
    return PermissionDecision(
        allowed=False,
        reason=Reason.DECIDER_SILENT,
        detail="One of the factory's two permission checks doesn't answer, so nothing was done."
        " Please try again later, or tell an admin.",
    )
