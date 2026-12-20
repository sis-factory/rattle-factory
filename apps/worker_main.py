"""Start the worker that runs the ticket workflows."""

import asyncio
import logging
import signal
from collections.abc import Mapping
from datetime import timedelta
from pathlib import Path

import httpx
from anthropic import AsyncAnthropic
from psycopg_pool import AsyncConnectionPool
from temporalio.client import Client
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.worker import Worker

from apps.settings import Settings, load_settings
from connectors.atlassian import Atlassian, JiraAccess
from connectors.claude import Claude
from connectors.claude_coder import ClaudeCoder
from connectors.claude_planner import ClaudePlanner
from connectors.file_directory import FileDirectory
from connectors.github import GitHub
from connectors.jira import JiraTickets
from connectors.jira_history import JiraHistory
from connectors.kubernetes_sandbox import KubernetesSandbox
from connectors.rattle_rules import RattleRules
from connectors.sample_coder import SampleCoder
from connectors.sample_planner import SamplePlanner
from contracts.models import Project
from contracts.ports import (
    CodeHost,
    Coder,
    Directory,
    EventStore,
    Memory,
    PermissionRules,
    PersonalAccess,
    Planner,
    Sandbox,
    SignalSender,
    Spending,
    TicketSource,
)
from gateway.catch_up import keep_up
from gateway.inbox import PostgresInbox
from orchestrator.access import Access
from orchestrator.activities import Activities
from orchestrator.budget import PostgresSpending
from orchestrator.client import TASK_QUEUE, TemporalSignals
from orchestrator.coding import Coding
from orchestrator.memory import PostgresMemory
from orchestrator.order import OrderKeeper
from orchestrator.order_workflow import OrderWorkflow
from orchestrator.store import PostgresEventStore
from orchestrator.workflow import TicketWorkflow
from security.openbao import OpenBaoPeople


def connect(
    *,
    tickets: TicketSource,
    personal: PersonalAccess,
    directory: Directory,
    rules: PermissionRules,
    events: EventStore,
    memory: Memory,
    spending: Spending,
    signals: SignalSender,
    planner: Planner,
    coder: Coder,
    code: CodeHost,
    sandbox: Sandbox,
    projects: Mapping[str, Project],
    link_url: str,
) -> tuple[Access, Activities, Coding]:
    """Gives each part only what it needs."""
    order = OrderKeeper(tickets, code, events, projects, signals)
    access = Access(tickets, personal, directory, rules, order, projects, link_url)
    return (
        access,
        Activities(
            access, personal, tickets, events, planner, signals, memory, order, spending, projects
        ),
        Coding(access, code, coder, sandbox, signals, spending, projects),
    )


def build_worker(
    client: Client, parts: tuple[Access, Activities, Coding], task_queue: str = TASK_QUEUE
) -> Worker:
    access, tickets, coding = parts
    return Worker(
        client,
        task_queue=task_queue,
        # A stop reaches running work with a heartbeat, so these may not be held back for long.
        max_heartbeat_throttle_interval=timedelta(seconds=3),
        workflows=[TicketWorkflow, OrderWorkflow],
        activities=[
            tickets.load,
            tickets.record,
            access.check,
            tickets.reply,
            tickets.labels,
            tickets.create_story,
            tickets.plan,
            tickets.review_reopening,
            tickets.background,
            tickets.save,
            tickets.notify,
            tickets.set_order,
            tickets.look_at_order,
            tickets.open_branch,
            tickets.recheck,
            tickets.keep_order,
            coding.write_code,
            coding.test_code,
            coding.open_pull,
        ],
    )


def choose_agents(settings: Settings) -> tuple[Planner, Coder]:
    if settings.claude_key:
        claude, levels = Claude(AsyncAnthropic(api_key=settings.claude_key)), settings.levels
        return ClaudePlanner(claude, levels), ClaudeCoder(claude, levels.coder)
    return SamplePlanner(), SampleCoder()


async def sweep(sandbox: KubernetesSandbox) -> None:
    while True:
        try:
            await sandbox.sweep()
        except httpx.HTTPError as error:
            logging.error("could not look for old sandboxes: %s", error)
        await asyncio.sleep(600)


async def protect(code: CodeHost, projects: Mapping[str, Project]) -> None:
    """Sets the branch rules of every repository. Needs its admin permission, so it may fail."""
    for repo in sorted({p.repo for p in projects.values()}):
        for _ in range(10):
            try:
                await code.protect(repo)
                break
            except httpx.HTTPError as error:
                logging.error("could not set the branch rules of %s: %s", repo, error)
                await asyncio.sleep(30)


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = await load_settings()
    planner, coder = choose_agents(settings)
    logging.info("agents: %s", settings.describe_agents())
    client = await Client.connect(
        settings.temporal_address,
        namespace=settings.temporal_namespace,
        data_converter=pydantic_data_converter,
    )
    stop = asyncio.Event()
    for name in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(name, stop.set)
    async with (
        AsyncConnectionPool(settings.database_url, open=False) as pool,
        settings.jira_http() as http,
        settings.github_http() as github_http,
        settings.openbao_http() as bao_http,
        settings.kubernetes_http() as kubernetes_http,
        httpx.AsyncClient(timeout=10) as person_http,
    ):
        events = PostgresEventStore(pool)
        await events.prepare()
        memory = PostgresMemory(pool)
        await memory.prepare()
        signals, code = TemporalSignals(client), GitHub(github_http)
        spending = PostgresSpending(pool)
        await spending.prepare()
        sandbox = KubernetesSandbox(
            kubernetes_http,
            settings.sandbox_namespace,
            settings.sandbox_image,
            settings.sandbox_runtime,
        )
        rules = RattleRules([settings.rules_program])
        tickets = JiraTickets(http)
        personal = JiraAccess(
            Atlassian(person_http, settings.atlassian_app),
            OpenBaoPeople(settings.openbao(bao_http)),
        )
        parts = connect(
            tickets=tickets,
            personal=personal,
            directory=FileDirectory.load(Path(settings.people_file)),
            rules=rules,
            events=events,
            memory=memory,
            spending=spending,
            signals=signals,
            planner=planner,
            coder=coder,
            code=code,
            sandbox=sandbox,
            projects=settings.projects,
            link_url=settings.link_url,
        )
        inbox = PostgresInbox(pool)
        await inbox.prepare()
        catching_up = asyncio.create_task(
            keep_up(inbox, JiraHistory(http), signals, settings.projects)
        )
        protecting = asyncio.create_task(protect(code, settings.projects))
        sweeping = asyncio.create_task(sweep(sandbox))
        async with build_worker(client, parts):
            await stop.wait()
        catching_up.cancel()
        protecting.cancel()
        sweeping.cancel()
        await rules.close()


if __name__ == "__main__":
    asyncio.run(main())
