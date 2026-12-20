"""The records every part of the factory shares. Fields are added, never renamed."""

import hashlib
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_validator

from contracts.states import (
    MOVES,
    NUMBERS,
    EpicState,
    Event,
    ItemKind,
    State,
    StoryState,
    TaskState,
)

SCHEMA_VERSION: Literal[1] = 1

JiraKey = Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9_]{1,30}-[1-9][0-9]{0,9}$")]
Name = Annotated[str, StringConstraints(min_length=1, max_length=200)]
FreeText = Annotated[str, StringConstraints(max_length=10_000)]


def fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


class Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Source(StrEnum):
    JIRA = "jira"
    GITHUB = "github"
    TEAMS = "teams"
    SYSTEM = "system"


class Role(StrEnum):
    DEVELOPER = "developer"
    ARCHITECT = "architect"
    PRODUCT_OWNER = "product_owner"
    ADMIN = "admin"


class ItemRef(Model):
    """One ticket, and the team and repository it belongs to."""

    kind: ItemKind
    team: Name
    repo: Name
    jira_key: JiraKey
    parent_key: JiraKey | None = None
    pull_request: int | None = Field(default=None, gt=0)
    task: int | None = Field(default=None, gt=0)  # a task has no ticket, so its story's key is used


class UserRef(Model):
    """A person. The Entra ID is the identity; the others are linked to it."""

    entra_id: UUID
    display_name: Name
    jira_account_id: Name | None = None
    github_login: Name | None = None


class Verb(StrEnum):
    START = "start"
    APPROVE = "approve"
    CHANGES = "changes"
    REJECT = "reject"
    SEND_BACK = "send_back"
    ANSWER = "answer"
    ACCEPT = "accept"
    STOP = "stop"
    RESUME = "resume"
    RETRY = "retry"
    RESTART = "restart"
    REDESIGN = "redesign"
    CANCEL = "cancel"
    REOPEN = "reopen"
    CONFIRM = "confirm"
    STATUS = "status"
    MESSAGE = "message"  # free text after @ai, such as a question on a line of code


class Command(Model):
    verb: Verb
    tasks: tuple[int, ...] = ()  # for "approve 1-2"; empty means all
    text: FreeText = ""


class ParseProblem(StrEnum):
    NOT_A_COMMAND = "not_a_command"
    EMPTY = "empty"
    BAD_TASK_LIST = "bad_task_list"
    REASON_REQUIRED = "reason_required"
    WRONG_WAY_TO_START = "wrong_way_to_start"


class ParseResult(Model):
    command: Command | None = None
    problem: ParseProblem | None = None


class Reason(StrEnum):
    ALLOWED = "allowed"
    ACCOUNT_NOT_LINKED = "account_not_linked"
    ACCOUNT_DISABLED = "account_disabled"
    JIRA_NOT_LINKED = "jira_not_linked"
    MISSING_ROLE = "missing_role"
    NO_TICKET_ACCESS = "no_ticket_access"
    NO_REPO_ACCESS = "no_repo_access"
    SERVICE_ACCOUNT_DENIED = "service_account_denied"
    MOVE_NOT_ALLOWED = "move_not_allowed"
    DECIDERS_DISAGREE = "deciders_disagree"
    DECIDER_SILENT = "decider_silent"


class PermissionDecision(Model):
    allowed: bool
    reason: Reason
    detail: FreeText = ""

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.allowed != (self.reason is Reason.ALLOWED):
            raise ValueError("allowed and reason contradict each other")
        return self


class AccessFacts(Model):
    """What each system says about a person, gathered fresh for every action."""

    linked: bool  # the directory knows whose account this is
    enabled: bool
    roles: frozenset[Role]  # in the team that owns the ticket
    jira_linked: bool  # the person signed in to Jira once, so that we can ask as them
    can_edit_ticket: bool  # the person's own Jira access
    can_touch_related: bool  # the same, for every other ticket the action changes or creates
    can_read_repo: bool  # the person's own repository access
    can_write_repo: bool
    service_account_can_edit_ticket: bool


class PersonFacts(Model):
    """What the directory and the code host say about a person."""

    enabled: bool
    roles: frozenset[Role]
    can_read_repo: bool
    can_write_repo: bool


class Linked(Model):
    """Another ticket that has to come first."""

    key: JiraKey
    kind: ItemKind
    done: bool


class PullRequest(Model):
    number: int
    head: str  # the branch it comes from
    base: str  # the branch it goes into
    sha: str
    url: str = ""
    merged: bool = False


class Outage(Model):
    """A time in which webhooks may have been lost. It ends when Jira has been read."""

    id: int
    since: AwareDatetime


class Missed(Model):
    """Something that happened in Jira, in the form of its webhook."""

    id: Name
    happened_at: AwareDatetime
    payload: dict[str, Any]


class JiraGrant(Model):
    """A person's permission to ask Jira in their name. Stored in OpenBao only."""

    account_id: Name
    display_name: Name
    refresh_token: str = Field(repr=False)


class Level(StrEnum):
    """How capable, and how costly, the model for a piece of work is."""

    CHEAP = "cheap"
    HIGH = "high"


class WorkRules(Model):
    """How a team works in a repository. Set for a team, and changed for a project if needed."""

    epics_into_features: bool = False  # epic, features, stories; instead of epic, stories
    stories_into_tasks: bool = True  # False: work starts at once on the story as a whole
    code_to_claude: bool = False  # whether source code may be sent to Claude
    max_cost_high: Decimal = Field(default=Decimal(5), gt=0)  # US dollars for one ticket
    max_cost_cheap: Decimal = Field(default=Decimal(1), gt=0)  # if only the cheap model is used


class Spent(Model):
    """What one ticket has cost, and which levels were used for it."""

    usd: Decimal = Decimal()
    levels: frozenset[Level] = frozenset()


class Project(Model):
    """Which team and repository a Jira project belongs to, and how they work."""

    team: Name
    repo: Name
    rules: WorkRules = WorkRules()


class StateChange(Model):
    """One entry in the log. A move that is not in the diagram cannot be recorded as allowed."""

    schema_version: Literal[1] = SCHEMA_VERSION
    event_id: UUID
    correlation_id: UUID  # links everything caused by one command
    occurred_at: AwareDatetime
    item: ItemRef
    from_state: EpicState | StoryState | TaskState
    to_state: EpicState | StoryState | TaskState
    from_number: int | None = None
    to_number: int | None = None
    resume_stack: tuple[EpicState | StoryState | TaskState, ...] = ()  # where to return to
    trigger: Event
    command: Command | None = None
    source: Source
    source_message_id: Name | None = None
    invoked_by: UserRef | None = None
    performed_by: Name
    decision: PermissionDecision
    approved_version: Name | None = None
    workflow_id: Name
    run_id: Name
    sandbox_id: Name | None = None
    commit_sha: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{40,64}$")] | None = None
    attempt: int = Field(default=1, ge=1)

    @model_validator(mode="before")
    @classmethod
    def _number(cls, data: object) -> object:
        if isinstance(data, dict):
            by_value = {s.value: n for s, n in NUMBERS.items()}
            data = dict(data)
            for side in ("from", "to"):
                number = by_value.get(str(data.get(f"{side}_state", "")))
                if data.setdefault(f"{side}_number", number) != number:
                    raise ValueError(f"{side}_number does not match {side}_state")
        return data

    @model_validator(mode="after")
    def _in_the_diagram(self) -> Self:
        for state in (self.from_state, self.to_state, *self.resume_stack):
            if state.value.split(".")[0] != self.item.kind.value:
                raise ValueError(f"{state} is not a state of a {self.item.kind}")
        if self.decision.allowed:
            if self.to_state not in MOVES.get((self.from_state, self.trigger), frozenset()):
                raise ValueError(
                    f"{self.from_state} cannot go to {self.to_state} on {self.trigger}"
                )
        elif self.from_state != self.to_state:
            raise ValueError("a refused action must not change the state")
        return self


class Signal(Model):
    """What the gateway hands to the workflow, whichever system it came from."""

    delivery_id: Name
    correlation_id: UUID
    item: ItemRef
    event: Event | None = None  # None when the message moves nothing, such as "status"
    command: Command | None = None
    problem: ParseProblem | None = None
    source: Source
    source_message_id: Name | None = None
    actor_account_id: Name | None = None  # the account in the source system
    order_changed: bool = False  # a status or a link changed in Jira
    moved_from: Name | None = None  # the status before, if the status changed


class Snapshot(Model):
    """Where an item stands, rebuilt from its last recorded change."""

    state: EpicState | StoryState | TaskState
    resume_stack: tuple[EpicState | StoryState | TaskState, ...] = ()


class DraftTask(Model):
    """A proposed story or task."""

    number: int = Field(ge=1)
    title: Name
    detail: FreeText = ""
    existing: JiraKey | None = None  # the ticket this item revises, if it already has one
    needs: tuple[int, ...] = ()  # earlier items that must be merged before this one


class Proposal(Model):
    """What an agent wants a person to approve."""

    summary: FreeText
    items: tuple[DraftTask, ...]
    version: Name  # fingerprint of exactly what was shown
    made_by: Name = "unknown"  # the model, or the stand-in
    ticket_version: Name | None = None  # fingerprint of the ticket text it was based on
    into_features: bool = False  # the items are features, not stories

    @model_validator(mode="after")
    def _in_order(self) -> Self:
        if any(not 1 <= n < item.number for item in self.items for n in item.needs):
            raise ValueError("an item can only need items before it")
        return self

    @classmethod
    def of(cls, summary: str, items: tuple[DraftTask, ...], made_by: str) -> Self:
        shown = "\x1f".join([summary, *(i.model_dump_json() for i in items)])
        return cls(summary=summary, items=items, version=fingerprint(shown), made_by=made_by)


class FileChange(Model):
    path: Name
    content: str | None  # the whole new file, or None to delete it


class CodeChange(Model):
    """What the coding agent wants to change."""

    summary: FreeText
    files: tuple[FileChange, ...]
    made_by: Name = "unknown"


class CodeRequest(Model):
    """Everything the coding agent is given, source code included."""

    task: DraftTask
    design: FreeText
    files: dict[str, str]
    previous: CodeChange | None = None
    feedback: str = ""  # why the previous change was refused, or how the tests failed


class Ran(Model):
    """How a command in a sandbox ended. The output was written by untrusted code."""

    ok: bool
    output: str = ""


class Exchange(Model):
    """Questions a person answered."""

    questions: tuple[FreeText, ...]
    answer: FreeText
    answered_by: Name


class ExistingStory(Model):
    """A story, or a feature, that came from an approved plan."""

    key: JiraKey
    title: Name
    is_feature: bool = False


class PlanRequest(Model):
    """Everything a planning agent is given. It sees ticket text only, never source code."""

    item: ItemRef
    ticket_text: str
    epic_text: str = ""  # for a story with an epic
    previous: Proposal | None = None
    feedback: FreeText = ""
    conversation: tuple[Exchange, ...] = ()
    existing: tuple[ExistingStory, ...] = ()
    may_ask: bool = True
    into_features: bool = False  # split an epic into features first


class AgentTurn(Model):
    """An agent either proposes something or asks first, never both."""

    proposal: Proposal | None = None
    questions: tuple[FreeText, ...] = ()
    cost: str = ""  # what the ticket has cost so far, in words

    @model_validator(mode="after")
    def _one_of_them(self) -> Self:
        if (self.proposal is None) == (not self.questions):
            raise ValueError("an agent must either propose or ask")
        return self


class Continue(StrEnum):
    """Where reopened work goes on."""

    PLAN_AGAIN = "plan_again"
    KEEP_DESIGN = "keep_design"  # the earlier design, approved again by a person
    SEND_BACK = "send_back"  # the epic has to change first


class ReopenRequest(Model):
    item: ItemRef
    ticket_text: str
    background: FreeText
    conversation: tuple[Exchange, ...]
    previous: Proposal | None = None


class ReopenReview(Model):
    """Either what is still unclear, or a summary for a person to confirm."""

    questions: tuple[FreeText, ...] = ()
    summary: FreeText = ""
    go_on: Continue = Continue.PLAN_AGAIN

    @model_validator(mode="after")
    def _one_of_them(self) -> Self:
        if bool(self.questions) == bool(self.summary):
            raise ValueError("a review must either ask or summarise")
        return self


__all__ = [name for name, value in list(globals().items()) if isinstance(value, type)] + ["State"]
