"""Turn a Jira webhook into a signal for the workflow. Pure, and the only place that knows
what Jira's webhook payloads look like."""

from collections.abc import Mapping
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from contracts.models import ItemRef, ParseProblem, Project, Signal, Source, Verb
from contracts.states import Event, ItemKind
from decisions.commands import event_for, parse
from decisions.order import project_of

ASK_LABEL = "ai"
TAKEN_LABEL = "ai-routed"
_EPIC_TYPES = {"epic", "feature"}


class Ignored(Exception):
    """A webhook the factory has no interest in."""


def plain_text(body: Any) -> str:
    """Comment text, whether Jira sends a string or its document format."""
    if isinstance(body, str):
        return body
    if not isinstance(body, Mapping):
        return ""
    if body.get("type") == "text":
        return str(body.get("text", ""))
    if body.get("type") == "mention":
        return str(body.get("attrs", {}).get("text", ""))
    if body.get("type") == "hardBreak":
        return "\n"
    if body.get("type") in {"blockquote", "codeBlock"}:
        return ""  # quoting someone's command must not repeat it
    inner = "".join(plain_text(part) for part in body.get("content", []))
    return inner + "\n" if body.get("type") in {"paragraph", "heading"} else inner


def translate(
    delivery_id: str, payload: Mapping[str, Any], projects: Mapping[str, Project], own_account: str
) -> Signal:
    kind = payload.get("webhookEvent")
    issue = payload.get("issue") or {}
    key = str(issue.get("key", ""))
    project = projects.get(project_of(key))
    if project is None:
        raise Ignored("the project is not onboarded")
    fields = issue.get("fields") or {}
    type_name = str((fields.get("issuetype") or {}).get("name", "")).lower()
    is_epic = type_name in _EPIC_TYPES
    # Named after what happened and not after the delivery, so that the same comment is handled
    # once, whether it came by webhook or was read after an outage.
    entry = payload.get("comment" if kind == "comment_created" else "changelog") or {}
    if entry.get("id"):
        delivery_id = f"{'comment' if kind == 'comment_created' else 'change'}:{entry['id']}"
    common: dict[str, Any] = {
        "delivery_id": delivery_id,
        "correlation_id": uuid5(NAMESPACE_URL, f"jira:{delivery_id}"),
        "item": ItemRef(
            kind=ItemKind.EPIC if is_epic else ItemKind.STORY,
            team=project.team,
            repo=project.repo,
            jira_key=key,
            parent_key=(fields.get("parent") or {}).get("key"),
        ),
        "source": Source.JIRA,
    }

    if kind == "comment_created":
        comment = payload.get("comment") or {}
        actor = (comment.get("author") or {}).get("accountId")
        _ignore_own(actor, own_account)
        read = parse(plain_text(comment.get("body")))
        if read.problem is ParseProblem.NOT_A_COMMAND:
            raise Ignored("the comment is not for the factory")
        event = event_for(read.command.verb) if read.command else None
        problem = read.problem
        if read.command and read.command.verb is Verb.START and not is_epic:
            event, problem = None, ParseProblem.WRONG_WAY_TO_START
        return Signal(
            **common,
            event=event,
            command=read.command,
            problem=problem,
            source_message_id=str(comment.get("id")),
            actor_account_id=actor,
        )

    if kind == "jira:issue_updated":
        actor = (payload.get("user") or {}).get("accountId")
        _ignore_own(actor, own_account)
        changelog = payload.get("changelog") or {}
        items = {str(i.get("field")): i for i in changelog.get("items", [])}
        labels = fields.get("labels") or []
        ours = is_epic or any(x == TAKEN_LABEL or x.startswith("factory-") for x in labels)
        if ours and items.keys() & {"status", "Link"}:
            common["order_changed"] = True
            if "status" in items:
                common["moved_from"] = str(items["status"].get("from"))
        for item in changelog.get("items", []):
            if item.get("field") != "labels":
                continue
            before = set((item.get("fromString") or "").split())
            after = set((item.get("toString") or "").split())
            message_id = str(changelog.get("id"))
            if ASK_LABEL in after - before:
                return Signal(
                    **common,
                    event=None if is_epic else Event.START,
                    problem=ParseProblem.WRONG_WAY_TO_START if is_epic else None,
                    source_message_id=message_id,
                    actor_account_id=actor,
                )
            if TAKEN_LABEL in before - after:
                return Signal(
                    **common, event=Event.STOP, source_message_id=message_id, actor_account_id=actor
                )
        if "order_changed" in common:
            return Signal(
                **common, source_message_id=str(changelog.get("id")), actor_account_id=actor
            )
    raise Ignored("nothing in this event concerns the factory")


def _ignore_own(actor: str | None, own_account: str) -> None:
    if not actor:
        raise Ignored("the event names no person")
    if actor == own_account:
        raise Ignored("the factory caused this event itself")
