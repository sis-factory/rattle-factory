"""The whole path on a real Temporal server: fake Jira sends signed webhooks to the real
gateway, the real workflow runs, and answers arrive back in fake Jira through its REST API."""

import asyncio
import contextlib
from datetime import timedelta
from decimal import Decimal
from functools import partial
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException
from temporalio.client import WorkflowExecutionStatus
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.testing import WorkflowEnvironment

from apps.fake_github import FakeGitHub
from apps.fake_jira import CLOUD_ID, OWN, FakeJira
from apps.worker_main import build_worker
from connectors.atlassian import Atlassian, AtlassianApp, JiraAccess
from connectors.file_directory import FileDirectory, Person
from connectors.github import GitHub
from connectors.jira import JiraTickets, _text
from connectors.jira_history import JiraHistory
from connectors.sample_coder import SampleCoder
from connectors.sample_planner import SamplePlanner
from contracts.models import (
    AgentTurn,
    CodeChange,
    FileChange,
    ItemRef,
    JiraGrant,
    Level,
    Project,
    Ran,
    Reason,
    Signal,
    UserRef,
    WorkRules,
)
from contracts.ports import AgentFailed
from contracts.states import Event
from decisions.permissions import decide
from gateway.app import Dispatcher, create_app
from gateway.catch_up import keep_up
from gateway.inbox import MemoryInbox
from orchestrator.activities import Activities
from orchestrator.budget import MemorySpending
from orchestrator.client import TemporalSignals, workflow_id
from orchestrator.memory import InProcessMemory
from orchestrator.store import MemoryEventStore
from orchestrator.workflow import TicketWorkflow
from security.openbao import MemoryPeople
from security.signatures import signed_by

PROJECTS = {"PAY": Project(team="pay", repo="acme/shop")}


def person(name, role, write=("acme/shop",), **more):
    user = UserRef(entra_id=uuid4(), display_name=name.title(), jira_account_id=name)
    return Person(user=user, roles={"pay": [role]}, read=["acme/shop"], write=write, **more)


APP = AtlassianApp(
    client_id="id",
    client_secret="secret",
    cloud_id=CLOUD_ID,
    return_to="http://link/link/done",
    sign_in_url="http://jira",
    auth_url="http://jira",
    api_url="http://jira",
)


class SlowPlanner(SamplePlanner):
    """Can be held back, to act while the agent is busy."""

    def __init__(self):
        self.go = asyncio.Event()
        self.go.set()
        self.requests = []
        self.price = ""
        self.next = []  # answers or errors to give before behaving normally

    async def plan(self, request, budget):
        await self.go.wait()
        self.requests.append(request)
        if self.price:
            await budget.hold(Level.HIGH, Decimal(self.price))
        if self.next:
            one = self.next.pop(0)
            if isinstance(one, Exception):
                raise one
            return one
        return await super().plan(request, budget)


class Coder(SampleCoder):
    def __init__(self):
        self.requests, self.next = [], []

    async def change(self, request, budget):
        self.requests.append(request)
        one = self.next.pop(0) if self.next else None
        if isinstance(one, Exception):
            raise one
        return one or await super().change(request, budget)


class Sandbox:
    def __init__(self):
        self.ran, self.next, self.go = [], [], asyncio.Event()
        self.go.set()
        self.stopped = 0

    async def run(self, files, command, seconds):
        self.ran.append(files)
        try:
            await self.go.wait()
        except asyncio.CancelledError:
            self.stopped += 1
            raise
        return self.next.pop(0) if self.next else Ran(ok=True, output="1 passed")


class SecondCheck:
    """Answers as the Rattle program does, or as a test wants."""

    def __init__(self):
        self.says = []

    async def decide(self, facts, state, event, *, direct):
        usual = decide(facts, state, event, direct=direct).reason
        return self.says[0] if self.says else usual


class Factory:
    def __init__(self, env):
        self.env, self.inbox, self.events = env, MemoryInbox(), MemoryEventStore()
        self.planner, self.memory = SlowPlanner(), InProcessMemory()
        self.coder, self.sandbox = Coder(), Sandbox()
        self.second = SecondCheck()
        self.projects = dict(PROJECTS)
        self.people = [
            person("ann", "architect"),
            person("olu", "product_owner", write=()),
            person("dev", "developer"),
            person("gone", "architect", enabled=False),
        ]

    @contextlib.asynccontextmanager
    async def running(self):
        queue = f"test-{uuid4()}"
        self.signals = signals = TemporalSignals(self.env.client, queue)
        self.dispatcher = dispatcher = Dispatcher(
            self.inbox, signals, PROJECTS, OWN, retry_seconds=0.05
        )
        app = create_app(
            self.inbox, dispatcher, partial(signed_by, ["s3cret"]), partial(signed_by, ["gh"])
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://gateway"
        ) as hook:
            self.jira = FakeJira(hook, "s3cret", retry_seconds=0.05)
            self.github = FakeGitHub(hook, "gh")
            async with (
                httpx.AsyncClient(
                    transport=httpx.ASGITransport(self.jira.app), base_url="http://jira"
                ) as rest,
                httpx.AsyncClient(
                    transport=httpx.ASGITransport(self.github.app), base_url="http://github"
                ) as github_rest,
            ):
                code = GitHub(github_rest)
                await code.protect("acme/shop")
                self.links = MemoryPeople()
                for one in self.people:
                    await self.link(one.user.jira_account_id)
                activities = Activities(
                    tickets=JiraTickets(rest),
                    access=JiraAccess(Atlassian(rest, APP), self.links),
                    link_url="http://link",
                    directory=FileDirectory(self.people),
                    events=self.events,
                    planner=self.planner,
                    signals=signals,
                    code=code,
                    coder=self.coder,
                    sandbox=self.sandbox,
                    rules=self.second,
                    memory=self.memory,
                    projects=self.projects,
                    spending=MemorySpending(),
                )
                history = JiraHistory(rest)
                reading = asyncio.create_task(
                    keep_up(self.inbox, history, signals, PROJECTS, every=0.05)
                )
                async with (
                    app.router.lifespan_context(app),
                    build_worker(self.env.client, activities, queue),
                ):
                    yield self
                reading.cancel()

    async def outage(self):
        await self.inbox.missed(timedelta(minutes=5))
        self.dispatcher.wake.set()

    async def link(self, account):
        token = self.jira.grant(account)
        await self.links.save(
            JiraGrant(account_id=account, display_name=account, refresh_token=token)
        )

    def rules(self, **rules):
        self.projects["PAY"] = PROJECTS["PAY"].model_copy(update={"rules": WorkRules(**rules)})

    async def check(self, pull, state):
        """Wait until the order check of a pull request has this state."""
        async with asyncio.timeout(20):
            while self.github.checks("acme/shop", pull).get("factory/order") != state:  # noqa: ASYNC110
                await asyncio.sleep(0.02)
        return self.github.repo("acme/shop")["statuses"][pull["head"]["sha"]][-1]["description"]

    async def tell(self, key, *events):
        """Moves that the coding step will cause once it exists."""
        for event in events:
            item = ItemRef(kind="story", team="pay", repo="acme/shop", jira_key=key)
            one = uuid4()
            signal = Signal(
                delivery_id=str(one), correlation_id=one, item=item, event=event, source="system"
            )
            await self.signals.send(signal)

    def replies(self, key):
        own = [c for c in self.jira.issues[key]["comments"] if c["author"]["accountId"] == OWN]
        return [_text(c["body"]) for c in own]

    async def until(self, key, text, count=1):
        async with asyncio.timeout(20):
            while sum(text in reply for reply in self.replies(key)) < count:  # noqa: ASYNC110
                await asyncio.sleep(0.02)
        return next(r for r in reversed(self.replies(key)) if text in r)

    def path(self, key, task=None):
        return [
            c.to_number
            for c in self.events.changes
            if c.item.jira_key == key and c.item.task == task and c.decision.allowed
        ]

    async def design(self, key):
        self.jira.add(key, "Story", "Search")
        self.jira.label(key, "ann", [{"add": "ai"}])
        await self.until(key, "tasks to approve (7)")

    def pull(self, number):
        return self.github.repo("acme/shop")["pulls"][number - 1]

    async def merge(self, number):
        await self.check(self.pull(number), "success")
        self.github.merge("acme/shop", number)


@pytest.fixture
async def factory():
    async with await WorkflowEnvironment.start_local(data_converter=pydantic_data_converter) as env:
        async with Factory(env).running() as running:
            yield running


async def test_from_epic_to_approved_tasks_and_back(factory):
    jira = factory.jira
    jira.add("PAY-1", "Epic", "Checkout")

    # Only the right people move the epic.
    jira.comment("PAY-1", "stranger", "@ai start")
    assert "doesn't know this account" in await factory.until("PAY-1", "Not done")
    jira.comment("PAY-1", "olu", "@ai start")
    plan = await factory.until("PAY-1", "plan to approve (1)")
    assert "Story 1 for Checkout" in plan and "not written by AI" in plan
    jira.comment("PAY-1", "ann", "@ai approve")
    assert "product owner" in await factory.until("PAY-1", "Not done", 2)
    jira.comment("PAY-1", "olu", "@ai approve")
    await factory.until("PAY-1", "Stories created: PAY-2, PAY-3, PAY-4")
    assert jira.issues["PAY-2"]["parent"] == "PAY-1"

    # A story does nothing until an architect adds the label; then the label changes.
    jira.label("PAY-2", "dev", [{"add": "ai"}])
    assert "architect" in await factory.until("PAY-2", "Not done")
    assert "ai" in jira.issues["PAY-2"]["labels"]
    jira.label("PAY-2", "dev", [{"remove": "ai"}])
    jira.label("PAY-2", "ann", [{"add": "ai"}])
    await factory.until("PAY-2", "tasks to approve (7)")
    assert "ai-routed" in jira.issues["PAY-2"]["labels"]
    assert "ai" not in jira.issues["PAY-2"]["labels"]

    # Only the first two tasks; the third has to wait for a merge.
    jira.comment("PAY-2", "ann", "@ai approve 1-9")
    await factory.until("PAY-2", "The design has tasks 1 to 3")
    jira.comment("PAY-2", "ann", "@ai approve 1-2")
    await factory.until("PAY-2", "Approved tasks: 1, 2.")
    jira.comment("PAY-2", "ann", "@ai approve 3")
    await factory.until("PAY-2", "must be merged first")

    # An unclear story goes back, the epic is planned again, and the story waits again.
    jira.label("PAY-3", "ann", [{"add": "ai"}])
    await factory.until("PAY-3", "tasks to approve (7)")
    jira.comment("PAY-3", "ann", "@ai send back who is the user?")
    await factory.until("PAY-1", "plan to approve (1)", 2)
    assert factory.planner.requests[-1].feedback == "PAY-3: who is the user?"
    assert jira.issues["PAY-3"]["labels"] and "ai-routed" not in jira.issues["PAY-3"]["labels"]
    jira.comment("PAY-1", "olu", "@ai approve")
    await factory.until("PAY-1", "The revised plan was sent to PAY-3")
    assert "The revised plan says: Story 2" in await factory.until("PAY-3", "waiting (3)")
    assert [s.key for s in factory.planner.requests[-1].existing] == ["PAY-2", "PAY-3", "PAY-4"]
    assert len(jira.issues) == 4  # no duplicate stories

    assert factory.path("PAY-1") == [0, 1, 2, 0, 1, 2]
    assert factory.path("PAY-2") == [4, 7, 8]
    assert factory.path("PAY-3") == [4, 7, 32, 3]
    approvals = [
        c
        for c in factory.events.changes
        if c.trigger is Event.APPROVE and c.decision.allowed and c.item.jira_key == "PAY-2"
    ]
    assert approvals[0].invoked_by.display_name == "Ann" and approvals[0].approved_version


async def test_people_can_stop_a_busy_agent_and_resume(factory):
    jira = factory.jira
    jira.add("PAY-7", "Bug", "Broken login")
    factory.planner.go.clear()
    jira.label("PAY-7", "ann", [{"add": "ai"}])
    await factory.until("PAY-7", "picked this up")
    jira.label("PAY-7", "dev", [{"remove": "ai-routed"}])  # removing the label pauses
    await factory.until("PAY-7", "paused (28)")
    jira.comment("PAY-7", "dev", "@ai resume")
    await factory.until("PAY-7", "Not done")
    factory.planner.go.set()
    jira.comment("PAY-7", "ann", "@ai resume")
    await factory.until("PAY-7", "tasks to approve (7)")
    jira.comment("PAY-7", "ann", "@ai send back unclear")
    await factory.until("PAY-7", "no epic to send it back to")
    assert factory.path("PAY-7") == [4, 28, 4, 7]


async def test_refusals_explain_themselves(factory):
    jira = factory.jira
    jira.add("PAY-8", "Story", "Search")
    jira.label("PAY-8", "gone", [{"add": "ai"}])
    await factory.until("PAY-8", "disabled")
    jira.no_edit.add(("ann", "PAY-8"))
    jira.label("PAY-8", "ann", [{"remove": "ai"}])
    jira.label("PAY-8", "ann", [{"add": "ai"}])
    await factory.until("PAY-8", "can't edit this story in Jira")
    jira.no_edit = {(OWN, "PAY-8")}
    jira.comment("PAY-8", "ann", "@ai send back unclear")
    await factory.until("PAY-8", "factory's own account")
    jira.no_edit.clear()
    jira.comment("PAY-8", "ann", "@ai start")
    await factory.until("PAY-8", "adding the label: ai")
    jira.comment("PAY-8", "ann", "@ai approve")
    await factory.until("PAY-8", "isn't possible while this is waiting (3)")
    jira.comment("PAY-8", "ann", "@ai changes")
    await factory.until("PAY-8", "what should change")
    assert factory.path("PAY-8") == []


async def test_waiting_expires_after_30_days_and_closes_after_60():
    async with await WorkflowEnvironment.start_time_skipping(
        data_converter=pydantic_data_converter
    ) as env:
        async with Factory(env).running() as factory:
            factory.jira.add("PAY-9", "Story", "Reports")
            factory.jira.label("PAY-9", "ann", [{"add": "ai"}])
            await factory.until("PAY-9", "tasks to approve (7)")
            handle = env.client.get_workflow_handle_for(TicketWorkflow.run, workflow_id("PAY-9"))
            await env.sleep(timedelta(days=29))
            assert factory.path("PAY-9") == [4, 7]
            await env.sleep(timedelta(days=2))
            await factory.until("PAY-9", "expired (30)")
            factory.jira.comment("PAY-9", "ann", "@ai restart")
            await factory.until("PAY-9", "tasks to approve (7)", 2)
            await env.sleep(timedelta(days=61))
            assert "@ai" not in await factory.until("PAY-9", "cancelled (31)")
            async with asyncio.timeout(10):
                while (await handle.describe()).status is WorkflowExecutionStatus.RUNNING:  # noqa: ASYNC110
                    await asyncio.sleep(0.05)
            assert factory.path("PAY-9") == [4, 7, 30, 7, 30, 31]


async def test_an_agent_asks_and_goes_on_with_the_answer(factory):
    jira = factory.jira
    jira.add("PAY-1", "Epic", "Checkout")
    ask = AgentTurn(questions=("Which countries?", "Which cards?"))
    factory.planner.next = [ask, ask, ask]
    jira.comment("PAY-1", "olu", "@ai start")
    asked = await factory.until("PAY-1", "question open (5)")
    assert "1. Which countries?" in asked and "2. Which cards?" in asked
    jira.comment("PAY-1", "stranger", "@ai answer all of them")
    await factory.until("PAY-1", "Not done")
    jira.comment("PAY-1", "dev", "@ai answer EU only, Visa")
    await factory.until("PAY-1", "question open (5)", 2)

    # Pausing an open question keeps the question.
    jira.comment("PAY-1", "olu", "@ai stop")
    await factory.until("PAY-1", "paused (28)")
    jira.comment("PAY-1", "olu", "@ai resume")
    assert "Which cards?" in await factory.until("PAY-1", "question open (5)", 3)
    jira.comment("PAY-1", "olu", "@ai answer as before")
    await factory.until("PAY-1", "question open (5)", 4)
    jira.comment("PAY-1", "olu", "@ai answer please decide")
    await factory.until("PAY-1", "plan to approve (1)")

    last = factory.planner.requests[-1]
    assert [r.may_ask for r in factory.planner.requests] == [True, True, True, False]
    assert last.conversation[0].answer == "EU only, Visa"
    assert last.conversation[0].answered_by == "Dev"
    assert last.conversation[0].questions == ask.questions
    assert factory.path("PAY-1") == [0, 5, 6, 0, 5, 28, 5, 6, 0, 5, 6, 0, 1]


async def test_a_failed_agent_says_why_and_can_be_retried(factory):
    factory.planner.next = [AgentFailed("Claude doesn't accept the factory's key.")]
    factory.jira.add("PAY-5", "Bug", "Broken login")
    factory.jira.label("PAY-5", "ann", [{"add": "ai"}])
    told = (await factory.until("PAY-5", "needs help (29)")).splitlines()
    assert told[1] == "Claude doesn't accept the factory's key."
    assert len(factory.planner.requests) == 1  # no paid retries of a hopeless call
    factory.jira.comment("PAY-5", "ann", "@ai retry")
    await factory.until("PAY-5", "tasks to approve (7)")


async def test_cancelled_work_is_reopened_only_after_answers_and_a_confirmation(factory):
    jira = factory.jira
    jira.add("PAY-6", "Story", "Search")
    jira.label("PAY-6", "ann", [{"add": "ai"}])
    await factory.until("PAY-6", "tasks to approve (7)")
    jira.comment("PAY-6", "ann", "@ai reject too expensive")
    await factory.until("PAY-6", "cancelled (31)")

    jira.comment("PAY-6", "dev", "@ai reopen")
    await factory.until("PAY-6", "needs the role architect")
    jira.comment("PAY-6", "ann", "@ai reopen")
    asked = await factory.until("PAY-6", "reopening (33)")
    assert "by Ann" in asked and "Reason given: too expensive" in asked
    assert "has not changed since" in asked and "5. Does anything else" in asked
    jira.comment("PAY-6", "ann", "@ai confirm")
    await factory.until("PAY-6", "answer the questions first")
    jira.comment("PAY-6", "dev", "@ai answer because I want it to be back")
    await factory.until("PAY-6", "needs the role architect", 2)

    jira.comment("PAY-6", "ann", "@ai answer dunno")
    await factory.until("PAY-6", "still unclear")
    jira.comment("PAY-6", "ann", "@ai confirm")
    await factory.until("PAY-6", "answer the questions first", 2)
    jira.comment("PAY-6", "ann", "@ai answer There is budget now. Please keep the design.")
    assert "tasks to approve (7)" in await factory.until("PAY-6", "Nothing starts until")
    assert factory.path("PAY-6")[-1] == 33 and len(factory.planner.requests) == 1
    jira.comment("PAY-6", "ann", "@ai confirm")
    shown = await factory.until("PAY-6", "Now: tasks to approve (7)", 2)
    assert "1. Task 1 for Search" in shown  # shown again, because it needs approving again
    assert factory.path("PAY-6") == [4, 7, 31, 33, 33, 33, 7]


async def test_reopening_after_30_days_starts_clean():
    async with await WorkflowEnvironment.start_time_skipping(
        data_converter=pydantic_data_converter
    ) as env:
        async with Factory(env).running() as factory:
            jira = factory.jira
            jira.add("PAY-4", "Story", "Reports")
            jira.label("PAY-4", "ann", [{"add": "ai"}])
            await factory.until("PAY-4", "tasks to approve (7)")
            jira.comment("PAY-4", "ann", "@ai cancel")
            await factory.until("PAY-4", "cancelled (31)")
            await env.sleep(timedelta(days=31))
            jira.comment("PAY-4", "ann", "@ai reopen")
            assert "No earlier plan is kept" in await factory.until("PAY-4", "reopening (33)")
            jira.comment("PAY-4", "ann", "@ai answer We need it now. Keep the design.")
            await factory.until("PAY-4", "go on at: designing (4)")
            jira.comment("PAY-4", "ann", "@ai confirm")
            await factory.until("PAY-4", "tasks to approve (7)", 2)
            assert factory.planner.requests[-1].previous is None
            assert "We need it now" in factory.planner.requests[-1].feedback


async def test_a_story_sent_back_to_an_epic_that_never_started(factory):
    jira = factory.jira
    jira.add("PAY-1", "Epic", "Checkout")
    jira.add("PAY-2", "Story", "Pay by card", "PAY-1")
    jira.comment("PAY-2", "ann", "@ai send back who is it for?")
    assert "PAY-2 was sent back" in await factory.until("PAY-1", "which is new")
    jira.comment("PAY-1", "olu", "@ai start")
    await factory.until("PAY-1", "plan to approve (1)")
    assert "who is it for?" in factory.planner.requests[-1].feedback
    jira.comment("PAY-1", "olu", "@ai approve")
    await factory.until("PAY-1", "The revised plan was sent to PAY-2")
    await factory.until("PAY-2", "waiting (3)")


async def test_nobody_gets_more_done_than_their_own_access_allows(factory):
    jira = factory.jira
    jira.add("PAY-1", "Epic", "Secret checkout")
    jira.add("PAY-2", "Story", "Pay by card", "PAY-1")

    # An architect who can't see the epic: the agent doesn't see it for them either.
    jira.no_view.add(("ann", "PAY-1"))
    jira.label("PAY-2", "ann", [{"add": "ai"}])
    await factory.until("PAY-2", "tasks to approve (7)")
    assert "Secret" not in factory.planner.requests[-1].epic_text
    assert "ann" not in factory.planner.requests[-1].model_dump_json()  # nor is the account sent
    # ... and can't change the epic by sending the story back to it.
    jira.comment("PAY-2", "ann", "@ai send back unclear")
    await factory.until("PAY-2", "changes or creates other tickets")
    assert factory.path("PAY-1") == []
    jira.no_view.clear()
    jira.comment("PAY-2", "ann", "@ai changes smaller")
    await factory.until("PAY-2", "tasks to approve (7)", 2)
    assert "Secret" in factory.planner.requests[-1].epic_text

    # A product owner who can't create tickets can't have the factory create them.
    jira.no_create.add("olu")
    jira.comment("PAY-1", "olu", "@ai start")
    await factory.until("PAY-1", "plan to approve (1)")
    jira.comment("PAY-1", "olu", "@ai approve")
    await factory.until("PAY-1", "changes or creates other tickets")
    assert len(jira.issues) == 2
    jira.no_create.clear()
    jira.comment("PAY-1", "olu", "@ai approve")
    await factory.until("PAY-1", "Stories created")


async def test_access_lost_while_waiting_stops_the_agent(factory):
    jira = factory.jira
    jira.add("PAY-3", "Bug", "Broken login")
    factory.planner.next = [AgentTurn(questions=("Which browser?",))]
    jira.label("PAY-3", "ann", [{"add": "ai"}])
    await factory.until("PAY-3", "question open (5)")
    jira.no_edit.add(("ann", "PAY-3"))
    jira.comment("PAY-3", "dev", "@ai answer all of them")  # the work is still Ann's
    await factory.until("PAY-3", "Ann may no longer do this")
    assert len(factory.planner.requests) == 1  # nothing more was sent to the agent
    jira.no_edit.clear()
    jira.comment("PAY-3", "ann", "@ai retry")
    await factory.until("PAY-3", "tasks to approve (7)")


async def test_a_person_links_their_jira_account_first(factory):
    jira = factory.jira
    await factory.links.forget("ann")
    jira.add("PAY-5", "Bug", "Broken login")
    jira.label("PAY-5", "ann", [{"add": "ai"}])
    assert "Open http://link/link and then" in await factory.until("PAY-5", "Not done")
    await factory.link("ann")
    jira.label("PAY-5", "ann", [{"remove": "ai"}])
    jira.label("PAY-5", "ann", [{"add": "ai"}])
    await factory.until("PAY-5", "tasks to approve (7)")

    # Withdrawing the link at Atlassian takes effect, and the useless sign-in is thrown away.
    jira.refresh.clear()
    jira.access.clear()
    jira.comment("PAY-5", "ann", "@ai approve")
    await factory.until("PAY-5", "Please link your Jira account once", 2)
    assert "ann" not in factory.links.held


async def test_a_story_can_be_worked_on_without_tasks(factory):
    factory.rules(stories_into_tasks=False)
    jira = factory.jira
    jira.add("PAY-9", "Bug", "Broken login")
    for who in ("dev", "ann"):  # only an architect may start it, as with approving a design
        jira.label("PAY-9", who, [{"add": "ai"}])
        await factory.until("PAY-9", "role architect" if who == "dev" else "as a whole")
        if who == "dev":
            jira.label("PAY-9", who, [{"remove": "ai"}])
    assert factory.path("PAY-9") == [8] and not factory.planner.requests
    assert jira.issues["PAY-9"]["labels"] == ["ai-routed"]
    jira.comment("PAY-9", "ann", "@ai approve 1")
    await factory.until("PAY-9", "there are no tasks to approve")

    # Stopping, cancelling and reopening lead back to the same place.
    jira.comment("PAY-9", "ann", "@ai stop")
    await factory.until("PAY-9", "Now: paused")
    jira.comment("PAY-9", "ann", "@ai resume")
    await factory.until("PAY-9", "as a whole", 3)
    jira.comment("PAY-9", "ann", "@ai cancel")
    await factory.until("PAY-9", "Now: cancelled")
    jira.comment("PAY-9", "ann", "@ai reopen")
    await factory.until("PAY-9", "@ai answer <your answers>")
    jira.comment("PAY-9", "ann", "@ai answer The budget is back and everything else stays the same")
    await factory.until("PAY-9", "It would go on at: in delivery (8)")
    jira.comment("PAY-9", "ann", "@ai confirm")
    await factory.until("PAY-9", "as a whole", 4)
    # A person can still ask for a design.
    jira.comment("PAY-9", "ann", "@ai redesign")
    await factory.until("PAY-9", "tasks to approve (7)")
    jira.comment("PAY-9", "ann", "@ai approve 1")
    await factory.until("PAY-9", "Approved tasks: 1.")


async def test_an_epic_can_be_split_into_features_first(factory):
    factory.rules(epics_into_features=True)
    jira = factory.jira
    jira.levels = {"Epic": 1, "Story": 0}
    jira.add("PAY-1", "Epic", "Checkout")
    jira.comment("PAY-1", "olu", "@ai start")
    await factory.until("PAY-1", "no Feature type between Epic and Story")
    jira.levels = {"Epic": 2, "Feature": 1, "Story": 0}
    jira.comment("PAY-1", "olu", "@ai retry")
    await factory.until("PAY-1", "1. Feature 1 for Checkout")
    jira.comment("PAY-1", "olu", "@ai approve")
    made = await factory.until("PAY-1", "Features created: ")
    feature = made.split("Features created: ")[1].split(",")[0]
    assert jira.issues[feature]["kind"] == "Feature"
    assert jira.issues[feature]["parent"] == "PAY-1"

    jira.comment(feature, "olu", "@ai start")
    await factory.until(feature, "1. Story 1 for Feature 1")
    jira.comment(feature, "olu", "@ai approve")
    made = await factory.until(feature, "Stories created: ")
    story = made.split("Stories created: ")[1].split(",")[0]
    assert jira.issues[story]["kind"] == "Story" and jira.issues[story]["parent"] == feature

    # A story goes back to its feature, which still makes stories.
    jira.comment(story, "ann", "@ai send back too vague")
    await factory.until(feature, "(revises ")
    assert not factory.planner.requests[-1].into_features
    # An epic goes on the way it began, also when the setting changes.
    factory.rules(epics_into_features=False)
    key = factory.planner.requests[0].item.jira_key
    assert key == "PAY-1"


async def test_the_cost_limit_stops_a_ticket_and_can_be_raised(factory):
    factory.rules(max_cost_high=2)
    factory.planner.price = "1.5"
    jira = factory.jira
    jira.add("PAY-1", "Epic", "Checkout")
    jira.comment("PAY-1", "olu", "@ai start")
    await factory.until("PAY-1", "Cost so far: $1.50 of at most $2.00.")
    jira.comment("PAY-1", "olu", "@ai changes smaller")
    stopped = await factory.until("PAY-1", "needs help (29)")
    assert "$1.50 of $2.00 is used" in stopped
    factory.rules(max_cost_high=4)
    jira.comment("PAY-1", "olu", "@ai retry")
    await factory.until("PAY-1", "Cost so far: $3.00 of at most $4.00.")


async def test_commands_missed_in_an_outage_are_found_and_done_once(factory):
    jira = factory.jira
    jira.add("PAY-1", "Epic", "Checkout")
    jira.comment("PAY-1", "olu", "@ai start")
    await factory.until("PAY-1", "plan to approve (1)")

    # Jira gets no answer, gives up, and people go on writing.
    hook, jira.hook = jira.hook, httpx.AsyncClient(transport=httpx.MockTransport(_down))
    jira.comment("PAY-1", "olu", "@ai changes fewer stories")
    for n in range(4, 9):
        jira.add(f"PAY-{n}", "Bug", "Broken login")
        jira.label(f"PAY-{n}", "ann", [{"add": "ai"}])
    jira.comment("PAY-4", "ann", "looks urgent")
    jira.label("PAY-5", "dev", [{"add": "later"}])
    while jira._sending:  # noqa: ASYNC110
        await asyncio.sleep(0.02)
    assert factory.path("PAY-1") == [0, 1] and not factory.path("PAY-4")

    jira.hook = hook
    await factory.outage()
    await factory.until("PAY-1", "Revised for: fewer stories")
    for n in range(4, 9):
        await factory.until(f"PAY-{n}", "tasks to approve (7)")

    # Reading the same time again repeats nothing, although webhooks had other names.
    jira.comment("PAY-4", "ann", "@ai approve 1")
    await factory.until("PAY-4", "ready for review")
    before = [len(i["comments"]) for i in jira.issues.values()]
    factory.inbox._rows = {k: v for k, v in factory.inbox._rows.items() if "catch-up" not in k}
    await factory.outage()
    while await factory.inbox.outages() or await factory.inbox.pending(1):  # noqa: ASYNC110
        await asyncio.sleep(0.02)
    await asyncio.sleep(0.5)
    assert [len(i["comments"]) for i in jira.issues.values()] == before
    assert factory.path("PAY-1") == [0, 1, 0, 1] and factory.path("PAY-4") == [4, 7, 8]


def _down(_):
    raise httpx.ConnectError("no answer")


async def test_branches_and_tickets_are_finished_in_order(factory):
    factory.rules(stories_into_tasks=False)
    jira, github, repo = factory.jira, factory.github, "acme/shop"
    jira.add("PAY-1", "Epic", "Checkout")
    jira.comment("PAY-1", "olu", "@ai start")
    assert "2. Story 2 for Checkout (after 1)" in await factory.until("PAY-1", "to approve (1)")
    jira.comment("PAY-1", "olu", "@ai approve")
    await factory.until("PAY-1", "PAY-3 can be finished only after PAY-2.")
    assert jira.blocked_by("PAY-3") == ["PAY-2"] and not jira.blocked_by("PAY-4")

    # A branch for the epic and one for each story, made when an architect starts the work.
    assert set(github.repo(repo)["branches"]) == {"main"}
    for key in ("PAY-2", "PAY-3", "PAY-4"):
        jira.label(key, "ann", [{"add": "ai"}])
        await factory.until(key, f"Branch: story/{key}. It is merged into feature/PAY-1.")
    stories = {f"story/PAY-{n}" for n in (2, 3, 4)}
    assert set(github.repo(repo)["branches"]) == {"main", "feature/PAY-1"} | stories

    # Pull requests can be merged only in order, and only into the right branch.
    second = github.pull(repo, "story/PAY-3", "feature/PAY-1")
    assert await factory.check(second, "failure") == "Must be merged first: PAY-2"
    with pytest.raises(HTTPException, match="405"):
        github.merge(repo, second["number"])
    wrong = github.pull(repo, "story/PAY-4", "main")
    assert "into feature/PAY-1" in await factory.check(wrong, "failure")
    whole = github.pull(repo, "feature/PAY-1", "main")
    assert "PAY-2, PAY-3, PAY-4" in await factory.check(whole, "failure")
    github.repo(repo)["branches"]["someone/typo"] = "0" * 40
    await factory.check(github.pull(repo, "someone/typo", "main"), "success")
    first = github.pull(repo, "story/PAY-2", "feature/PAY-1")
    await factory.check(first, "success")
    github.merge(repo, first["number"])
    await factory.check(second, "success")  # by itself, once the first is merged
    github.merge(repo, second["number"])

    # Jira tickets too: closing one early puts it back, with the reason.
    jira.move("PAY-3", "ann", "5")
    await factory.until("PAY-3", "I moved this back: PAY-2 must be finished first.")
    assert jira.issues["PAY-3"]["status"] == "1"
    jira.move("PAY-1", "olu", "5")
    await factory.until("PAY-1", "I moved this back: PAY-2, PAY-3, PAY-4 must be finished first.")
    for key in ("PAY-2", "PAY-3"):
        jira.move(key, "ann", "5")
    await factory.until("PAY-2", "Branch")

    # People change the order in Jira. Here PAY-4 has to wait for a ticket of their own.
    jira.add("PAY-9", "Bug", "Broken login")
    right = github.pull(repo, "story/PAY-4", "feature/PAY-1")
    await factory.check(right, "success")
    jira.link("PAY-9", "PAY-4", "ann")
    assert await factory.check(right, "failure") == "Must be merged first: PAY-9"
    # Accepting a story is held back in the same way.
    await factory.tell("PAY-4", Event.TASKS_FINISHED, Event.CHECK_PASSED)
    await factory.until("PAY-4", "to accept (24)")
    jira.comment("PAY-4", "olu", "@ai accept")
    await factory.until("PAY-4", "These must be finished first: PAY-9.")
    # Cancelled work blocks nothing.
    jira.label("PAY-9", "ann", [{"add": "ai"}])
    await factory.until("PAY-9", "Branch: story/PAY-9. It is merged into main.")
    jira.comment("PAY-9", "ann", "@ai cancel")
    await factory.until("PAY-9", "Now: cancelled")
    await factory.check(right, "success")
    jira.comment("PAY-4", "olu", "@ai accept")
    await factory.until("PAY-4", "Now: done (25)")
    assert jira.issues["PAY-2"]["status"] == jira.issues["PAY-3"]["status"] == "5"


async def test_features_have_branches_inside_the_epic(factory):
    factory.rules(epics_into_features=True)
    jira = factory.jira
    jira.add("PAY-1", "Epic", "Checkout")
    jira.add("PAY-2", "Feature", "Cards", "PAY-1")
    jira.add("PAY-3", "Story", "Visa", "PAY-2")
    jira.label("PAY-3", "ann", [{"add": "ai"}])
    await factory.until("PAY-3", "to approve (7)")
    jira.comment("PAY-3", "ann", "@ai approve 2")
    await factory.until("PAY-3", "These tasks need 1 as well.")
    jira.comment("PAY-3", "ann", "@ai approve")
    await factory.until("PAY-3", "Branch: story/PAY-3. It is merged into feature/PAY-2.")
    pull = factory.github.pull("acme/shop", "feature/PAY-2", "main")
    assert "into feature/PAY-1" in await factory.check(pull, "failure")


async def test_approved_tasks_become_pull_requests_one_after_the_other(factory):
    jira, github, repo = factory.jira, factory.github, "acme/shop"
    await factory.design("PAY-2")
    jira.comment("PAY-2", "ann", "@ai approve 1-2")
    told = await factory.until("PAY-2", "Task 1 is ready for review")
    assert "/pull/1" in told and "not written by AI" in told
    pull = factory.pull(1)
    assert (pull["head"]["ref"], pull["base"]["ref"]) == ("task/PAY-2-1", "story/PAY-2")
    assert "tests/test_shop.py" in factory.sandbox.ran[0]  # the whole project, with the change
    assert "sample_1_1.py" in factory.sandbox.ran[0]
    assert "sample_1_1.py" in github.files(repo, pull["head"]["sha"])
    assert factory.path("PAY-2", 1) == [10, 11, 12, 13, 14] and factory.path("PAY-2", 2) == [10]

    # The story waits for its tasks, and the next task waits for a person to merge this one.
    story = github.pull(repo, "story/PAY-2", "main")
    assert await factory.check(story, "failure") == "Must be merged first: task 1, task 2"
    jira.comment("PAY-2", "ann", "@ai status")
    assert "Task 2: queued (10)" in await factory.until("PAY-2", "Task 1: awaiting review (14)")
    await factory.merge(1)
    await factory.until("PAY-2", "Task 1 is merged. Not approved yet: 3.")
    await factory.until("PAY-2", "Task 2 is ready for review")
    assert "sample_1_1.py" in factory.coder.requests[1].files  # it builds on what was merged
    assert factory.path("PAY-2", 1)[-2:] == [19, 20]
    await factory.merge(3)
    await factory.until("PAY-2", "Task 2 is merged")
    await factory.check(story, "success")
    jira.comment("PAY-2", "ann", "@ai approve")
    await factory.until("PAY-2", "Task 3 is ready for review")
    await factory.check(story, "failure")
    await factory.merge(4)
    await factory.until("PAY-2", "That was the last one")


async def test_the_coder_gets_one_more_try_and_then_a_person_is_asked(factory):
    await factory.design("PAY-2")
    key = "sk-ant-" + "a" * 20
    secret = CodeChange(summary="x", files=(FileChange(path="a.py", content=f"k = '{key}'"),))
    factory.coder.next = [secret]
    factory.sandbox.next = [Ran(ok=False, output="1 failed: boom")]
    factory.jira.comment("PAY-2", "ann", "@ai approve 1")
    told = await factory.until("PAY-2", "needs help (29)")
    assert "refused 2 times" in told and "1 failed: boom" in told
    first, second = factory.coder.requests
    assert "looks like a password" in second.feedback and second.previous == secret
    assert len(factory.sandbox.ran) == 1  # what breaks a rule never runs
    assert not factory.github.repo("acme/shop")["pulls"]
    assert all(key not in reply for reply in factory.replies("PAY-2"))
    assert factory.path("PAY-2", 1) == [10, 11, 12, 11, 12, 11, 29]

    factory.jira.comment("PAY-2", "ann", "@ai retry")
    await factory.until("PAY-2", "Task 1 is ready for review")
    assert "1 failed: boom" in factory.coder.requests[2].feedback


async def test_work_on_a_task_can_be_stopped_and_goes_on_where_it_was(factory):
    jira = factory.jira
    await factory.design("PAY-2")
    factory.sandbox.go.clear()
    jira.comment("PAY-2", "ann", "@ai approve 1")
    async with asyncio.timeout(20):
        while not factory.sandbox.ran:  # noqa: ASYNC110
            await asyncio.sleep(0.02)
    jira.comment("PAY-2", "dev", "@ai stop")
    await factory.until("PAY-2", "paused (28)")
    async with asyncio.timeout(20):
        while not factory.sandbox.stopped:  # noqa: ASYNC110
            await asyncio.sleep(0.02)
    assert factory.path("PAY-2", 1) == [10, 11, 12, 28]
    factory.sandbox.go.set()
    # Olu may resume work, but can't change code, so nothing is published for Olu.
    jira.comment("PAY-2", "olu", "@ai resume")
    await factory.until("PAY-2", "Olu can't have code changed")
    assert not factory.github.repo("acme/shop")["pulls"]
    jira.comment("PAY-2", "ann", "@ai retry")
    await factory.until("PAY-2", "Task 1 is ready for review")
    assert len(factory.coder.requests) == 1  # the change was kept

    # Merged while paused: noticed after it goes on.
    jira.comment("PAY-2", "ann", "@ai stop")
    await factory.until("PAY-2", "paused (28)", 2)
    await factory.merge(1)
    jira.comment("PAY-2", "ann", "@ai resume")
    await factory.until("PAY-2", "Task 1 is merged")


async def test_a_closed_pull_request_leads_to_a_new_one_on_request(factory):
    await factory.design("PAY-2")
    factory.jira.comment("PAY-2", "ann", "@ai approve 1")
    await factory.until("PAY-2", "ready for review")
    factory.github.close("acme/shop", 1)
    await factory.until("PAY-2", "was closed without merging")
    assert factory.path("PAY-2", 1)[-1] == 21
    factory.jira.comment("PAY-2", "ann", "@ai retry")
    await factory.until("PAY-2", "ready for review", 2)
    assert factory.pull(2)["head"]["ref"] == "task/PAY-2-1-2"
    assert "closed the earlier" in factory.coder.requests[1].feedback

    # After cancelling, the story waits for nothing any more.
    factory.jira.comment("PAY-2", "ann", "@ai cancel")
    await factory.until("PAY-2", "cancelled (31)")
    assert factory.path("PAY-2", 1)[-1] == 31
    await factory.check(factory.github.pull("acme/shop", "story/PAY-2", "main"), "success")


async def test_source_code_goes_to_claude_only_where_that_is_allowed(factory):
    await factory.design("PAY-2")
    factory.coder.sends_code_away = True
    factory.jira.comment("PAY-2", "ann", "@ai approve 1")
    await factory.until("PAY-2", "doesn't allow its source code to be sent to Claude")
    assert not factory.coder.requests
    factory.rules(code_to_claude=True)
    factory.jira.comment("PAY-2", "ann", "@ai retry")
    await factory.until("PAY-2", "ready for review")


async def test_an_action_needs_a_yes_from_both_permission_checks(factory):
    await factory.design("PAY-2")
    before = factory.path("PAY-2")
    factory.second.says = [Reason.MISSING_ROLE]
    factory.jira.comment("PAY-2", "ann", "@ai approve 1")
    await factory.until("PAY-2", "two permission checks disagree")
    factory.second.says = [None]
    factory.jira.comment("PAY-2", "ann", "@ai approve 1")
    await factory.until("PAY-2", "doesn't answer, so nothing was done")
    # A yes from Rattle alone isn't enough either: Olu may not approve a design.
    factory.second.says = [Reason.ALLOWED]
    factory.jira.comment("PAY-2", "olu", "@ai approve 1")
    await factory.until("PAY-2", "two permission checks disagree", 2)
    assert factory.path("PAY-2") == before and not factory.coder.requests
    factory.second.says = []
    factory.jira.comment("PAY-2", "ann", "@ai approve 1")
    await factory.until("PAY-2", "Task 1 is ready for review")
