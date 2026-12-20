"""One approved task becomes a pull request: write, test, open. Each step is safe to retry."""

from collections.abc import Mapping
from dataclasses import dataclass

from temporalio import activity

from contracts.models import CodeRequest, Project
from contracts.ports import AgentFailed, CodeHost, Coder, Sandbox, SignalSender, Spending
from contracts.states import ItemKind
from decisions.coding import apply, problems, without_mentions
from decisions.order import branch_of, rules_of, task_branch
from orchestrator.access import Access
from orchestrator.budget import TicketBudget
from orchestrator.heartbeat import with_heartbeat
from orchestrator.messages import Opened, TaskWork, Tested, Written

TEST_COMMAND = ("pytest", "-q", "-p", "no:cacheprovider")
TEST_SECONDS = 300


@dataclass
class Coding:
    access: Access
    code: CodeHost
    coder: Coder
    sandbox: Sandbox
    signals: SignalSender
    spending: Spending
    projects: Mapping[str, Project]

    @activity.defn
    async def write_code(self, work: TaskWork) -> Written:
        await self.access.may_write(work.order)
        key, repo = work.item.jira_key, work.item.repo
        rules = rules_of(self.projects, key)
        if self.coder.sends_code_away and not rules.code_to_claude:
            raise AgentFailed(
                "This project doesn't allow its source code to be sent to Claude, so there is"
                " nothing I can write. An admin can change the setting code_to_claude."
            )
        base = await self.code.tip(repo, branch_of(ItemKind.STORY, key))
        request = CodeRequest(
            task=work.task,
            design=work.design,
            files=await with_heartbeat(self.code.files(repo, base)),
            previous=work.run.change,
            feedback=work.run.feedback,
        )
        budget = TicketBudget(self.spending, key, rules)
        change = await with_heartbeat(self.coder.change(request, budget))
        return Written(base=base, change=change, cost=await budget.describe())

    @activity.defn
    async def test_code(self, work: TaskWork) -> Tested:
        """The checks come first, so a change that breaks a rule never runs at all."""
        change = work.run.change
        assert change is not None  # noqa: S101 - the workflow tests only what was written
        files = await with_heartbeat(self.code.files(work.item.repo, work.run.base))
        if found := problems(files, change):
            return Tested(ok=False, why="\n".join(found))
        ran = await with_heartbeat(
            self.sandbox.run(apply(files, change), TEST_COMMAND, TEST_SECONDS)
        )
        return Tested(ok=ran.ok, why="" if ran.ok else f"The tests failed:\n{ran.output[-6000:]}")

    @activity.defn
    async def open_pull(self, work: TaskWork) -> Opened:
        """Can be repeated at any point: what exists already is used and never overwritten."""
        await self.access.may_write(work.order)
        key, repo, run, change = work.item.jira_key, work.item.repo, work.run, work.run.change
        assert change is not None  # noqa: S101 - the workflow publishes only what was tested
        branch = task_branch(key, work.task.number, run.attempt)
        title = without_mentions(f"{key} task {work.task.number}: {work.task.title}")
        if not await self.code.has_branch(repo, branch):
            commit = await self.code.commit(repo, run.base, change, title)
            await self.code.new_branch(repo, branch, commit)
        pull = await self.code.find_pull(repo, branch)
        if pull is None:
            text = (
                f"{without_mentions(change.summary)}\n\n"
                f"Written by {change.made_by} for {key}. The tests passed in a sandbox. A person"
                " reviews and merges this."
            )
            base = branch_of(ItemKind.STORY, key)
            pull = await self.code.open_pull(repo, branch, base, title[:250], text)
        await self.signals.recheck(repo)
        return Opened(number=pull.number, url=pull.url)
