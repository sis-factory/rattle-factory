"""Hands a signal to the ticket's workflow, starting the workflow if there is none."""

from datetime import timedelta

from temporalio.client import Client

from contracts.models import Signal
from orchestrator.order_workflow import OrderWorkflow
from orchestrator.workflow import TicketWorkflow

TASK_QUEUE = "factory"
KEEP_CLOSED = timedelta(days=30)


def workflow_id(key: str) -> str:
    return f"ticket-{key}"


class TemporalSignals:
    def __init__(self, client: Client, task_queue: str = TASK_QUEUE) -> None:
        self._client, self._task_queue = client, task_queue

    async def send(self, signal: Signal) -> None:
        await self._client.start_workflow(
            TicketWorkflow.run,
            args=[signal.item, None],
            id=workflow_id(signal.item.jira_key),
            task_queue=self._task_queue,
            start_signal="receive",
            start_signal_args=[signal],
        )

    async def recheck(self, repo: str) -> None:
        await self._client.start_workflow(
            OrderWorkflow.run,
            repo,
            id=f"order-{repo}",
            task_queue=self._task_queue,
            start_signal="look",
        )
