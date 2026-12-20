"""Who may do what. Pure: facts in, decision out.

An action needs all of these at once: a linked and enabled account, a role in the team, the
person's own Jira and repository access, and the service account's access.
"""

from contracts.models import AccessFacts, PermissionDecision, Reason, Role
from contracts.states import EpicState, Event, State, StoryState, TaskState, kind_of

_ANY = frozenset(Role)
_ARCHITECT = frozenset({Role.ARCHITECT, Role.ADMIN})
_OWNER = frozenset({Role.PRODUCT_OWNER, Role.ADMIN})
_LEADS = _ARCHITECT | _OWNER

_OWNER_STATES: frozenset[State] = frozenset({StoryState.TO_ACCEPT})
_REOPENING: frozenset[State] = frozenset(
    {EpicState.REOPENING, StoryState.REOPENING, TaskState.REOPENING}
)


def roles_for(state: State, event: Event | None) -> frozenset[Role]:
    """Roles that may cause this event here. An empty set means no person may."""
    approver = _OWNER if isinstance(state, EpicState) or state in _OWNER_STATES else _ARCHITECT
    match event:
        case Event.ANSWER if state in _REOPENING:
            return approver
        case None | Event.ANSWER | Event.STOP | Event.ASK | Event.CHANGE_CODE:
            return _ANY
        case Event.START:
            return _LEADS if isinstance(state, EpicState) else _ARCHITECT
        case Event.APPROVE | Event.CHANGES | Event.REJECT | Event.ACCEPT:
            return approver
        case Event.REOPEN | Event.CONFIRM:
            return approver
        case Event.STORY_SENT_BACK:
            return _LEADS  # no command causes this; it is checked again on the epic
        case Event.SEND_BACK | Event.RESUME | Event.RETRY | Event.RESTART | Event.CANCEL:
            return _LEADS
        case Event.REDESIGN:
            return _ARCHITECT
        case _:
            return frozenset()


def decide(
    facts: AccessFacts, state: State, event: Event | None, *, direct: bool = False
) -> PermissionDecision:
    """``direct`` means that this team starts on a story without a design to approve."""
    writes = event is Event.CHANGE_CODE or (
        isinstance(state, StoryState)
        and (event is Event.APPROVE or (direct and event in {Event.START, Event.CONFIRM}))
    )

    def no(reason: Reason, detail: str) -> PermissionDecision:
        return PermissionDecision(allowed=False, reason=reason, detail=detail)

    if not facts.linked:
        return no(Reason.ACCOUNT_NOT_LINKED, "The factory doesn't know this account. Ask an admin.")
    if not facts.enabled:
        return no(Reason.ACCOUNT_DISABLED, "This account is disabled.")
    needed = roles_for(state, event)
    if not facts.roles & needed:
        names = " or ".join(sorted(r.value.replace("_", " ") for r in needed - {Role.ADMIN}))
        return no(Reason.MISSING_ROLE, f"This needs the role {names or 'of the factory itself'}.")
    if not facts.jira_linked:
        return no(Reason.JIRA_NOT_LINKED, "Please link your Jira account once.")
    if not facts.can_edit_ticket:
        return no(Reason.NO_TICKET_ACCESS, f"You can't edit this {kind_of(state)} in Jira.")
    if not facts.can_touch_related:
        return no(
            Reason.NO_TICKET_ACCESS,
            "This also changes or creates other tickets, and your own Jira access doesn't allow"
            " that.",
        )
    if not facts.can_read_repo or (writes and not facts.can_write_repo):
        return no(Reason.NO_REPO_ACCESS, "Your own access to the repository doesn't allow this.")
    if not facts.service_account_can_edit_ticket:
        return no(Reason.SERVICE_ACCOUNT_DENIED, "The factory's own account can't edit this.")
    return PermissionDecision(allowed=True, reason=Reason.ALLOWED)
