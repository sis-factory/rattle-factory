"""What the workflows and their activities say to each other."""

from contracts.models import (
    CodeChange,
    DraftTask,
    ItemRef,
    Model,
    PermissionDecision,
    PlanRequest,
    ReopenRequest,
    Snapshot,
    UserRef,
)
from orchestrator.carry import Carry, Check, TaskRun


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
