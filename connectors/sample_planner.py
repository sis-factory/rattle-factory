"""Stands in for the two AI agents when no Claude key is set. It returns the same sample each
time. A ticket whose text contains "ask me" gets a question first, so that path can be tried."""

from contracts.models import (
    AgentTurn,
    Continue,
    DraftTask,
    PlanRequest,
    Proposal,
    ReopenRequest,
    ReopenReview,
)
from contracts.ports import Budget
from contracts.states import ItemKind


class SamplePlanner:
    async def plan(self, request: PlanRequest, budget: Budget) -> AgentTurn:
        if "ask me" in request.ticket_text.lower() and not request.conversation:
            return AgentTurn(questions=("Sample question, not written by AI: who is this for?",))
        what = "Story" if request.item.kind is ItemKind.EPIC else "Task"
        if request.into_features:
            what = "Feature"
        title = request.ticket_text.split("\n")[0][:80]
        changed = f" Revised for: {request.feedback}" if request.feedback else ""
        summary = f"Sample breakdown of “{title}”, not written by AI.{changed}"
        items = tuple(
            DraftTask(
                number=n,
                title=f"{what} {n} for {title}",
                needs=(1,) if n == 2 else (),
                existing=request.existing[n - 1].key if n <= len(request.existing) else None,
            )
            for n in range(1, 4)
        )
        return AgentTurn(proposal=Proposal.of(summary[:10_000], items, "sample"))

    async def review_reopening(self, request: ReopenRequest, budget: Budget) -> ReopenReview:
        answer = request.conversation[-1].answer
        if len(answer) < 20:
            return ReopenReview(questions=("Please say a little more about each question.",))
        keep = "keep the design" in answer.lower()
        return ReopenReview(
            summary=f"Sample summary, not written by AI. You said: {answer}"[:10_000],
            go_on=Continue.KEEP_DESIGN if keep else Continue.PLAN_AGAIN,
        )
