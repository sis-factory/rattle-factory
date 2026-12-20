"""Start the worker that runs the ticket workflows."""

import asyncio
import logging
import signal
from collections.abc import Mapping
from pathlib import Path

import httpx
from anthropic import AsyncAnthropic
from psycopg_pool import AsyncConnectionPool
from temporalio.client import Client
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.worker import Worker

from apps.settings import Settings, load_settings
from connectors.atlassian import Atlassian, JiraAccess
from connectors.claude_planner import ClaudePlanner
from connectors.file_directory import FileDirectory
from connectors.github import GitHub
from connectors.jira import JiraTickets
from connectors.jira_history import JiraHistory
from connectors.sample_planner import SamplePlanner
from contracts.models import Project
from contracts.ports import CodeHost, Planner
from gateway.catch_up import keep_up
from gateway.inbox import PostgresInbox
from orchestrator.activities import Activities
from orchestrator.budget import PostgresSpending
from orchestrator.client import TASK_QUEUE, TemporalSignals
from orchestrator.memory import PostgresMemory
from orchestrator.order_workflow import OrderWorkflow
from orchestrator.store import PostgresEventStore
from orchestrator.workflow import TicketWorkflow
from security.openbao import OpenBaoPeople


def build_worker(client: Client, activities: Activities, task_queue: str = TASK_QUEUE) -> Worker:
    return Worker(
        client,
        task_queue=task_queue,
        workflows=[TicketWorkflow, OrderWorkflow],
        activities=[
            activities.load,
            activities.record,
            activities.check,
            activities.reply,
            activities.labels,
            activities.create_story,
            activities.plan,
            activities.review_reopening,
            activities.background,
            activities.save,
            activities.notify,
            activities.set_order,
            activities.look_at_order,
            activities.open_branch,
            activities.recheck,
            activities.keep_order,
        ],
    )


def choose_planner(settings: Settings) -> Planner:
    if settings.claude_key:
        return ClaudePlanner(AsyncAnthropic(api_key=settings.claude_key), settings.levels)
    return SamplePlanner()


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
    planner = choose_planner(settings)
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
        httpx.AsyncClient(timeout=10) as person_http,
    ):
        events = PostgresEventStore(pool)
        await events.prepare()
        memory = PostgresMemory(pool)
        await memory.prepare()
        signals, code = TemporalSignals(client), GitHub(github_http)
        spending = PostgresSpending(pool)
        await spending.prepare()
        activities = Activities(
            tickets=JiraTickets(http),
            access=JiraAccess(
                Atlassian(person_http, settings.atlassian_app),
                OpenBaoPeople(settings.openbao(bao_http)),
            ),
            directory=FileDirectory.load(Path(settings.people_file)),
            events=events,
            planner=planner,
            signals=signals,
            code=code,
            memory=memory,
            link_url=settings.link_url,
            projects=settings.projects,
            spending=spending,
        )
        inbox = PostgresInbox(pool)
        await inbox.prepare()
        catching_up = asyncio.create_task(
            keep_up(inbox, JiraHistory(http), signals, settings.projects)
        )
        protecting = asyncio.create_task(protect(code, settings.projects))
        async with build_worker(client, activities):
            await stop.wait()
        catching_up.cancel()
        protecting.cancel()


if __name__ == "__main__":
    asyncio.run(main())
