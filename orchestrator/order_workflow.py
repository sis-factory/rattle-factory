"""One workflow per repository keeps the order check on its pull requests current."""

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy

with workflow.unsafe.imports_passed_through():
    from orchestrator.activities import Activities


@workflow.defn
class OrderWorkflow:
    def __init__(self) -> None:
        self._asked = False

    @workflow.signal
    def look(self) -> None:
        self._asked = True

    @workflow.run
    async def run(self, repo: str) -> None:
        while self._asked:  # asked again while looking: look once more
            self._asked = False
            await workflow.execute_activity_method(
                Activities.recheck,
                repo,
                start_to_close_timeout=timedelta(minutes=5),
                retry_policy=RetryPolicy(maximum_interval=timedelta(minutes=1)),
            )
