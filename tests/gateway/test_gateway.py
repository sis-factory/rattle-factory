import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from psycopg_pool import AsyncConnectionPool

from contracts.models import ParseProblem, Project, Source
from contracts.states import Event, ItemKind
from gateway.app import MAX_BODY, Dispatcher, create_app
from gateway.catch_up import catch_up
from gateway.inbox import PostgresInbox
from gateway.jira_events import Ignored, plain_text, translate
from tests.stand_ins import MemoryInbox

PROJECTS = {"PAY": Project(team="pay", repo="shop")}


def comment(text, author="ann", kind="Story", key="PAY-7"):
    return {
        "webhookEvent": "comment_created",
        "comment": {"id": "1", "author": {"accountId": author}, "body": text},
        "issue": {"key": key, "fields": {"issuetype": {"name": kind}, "parent": {"key": "PAY-1"}}},
    }


def labels(before, after, author="ann", kind="Story"):
    item = {"field": "labels", "fromString": before, "toString": after}
    return {
        "webhookEvent": "jira:issue_updated",
        "user": {"accountId": author},
        "changelog": {"id": "5", "items": [item]},
        "issue": {"key": "PAY-7", "fields": {"issuetype": {"name": kind}}},
    }


def read(payload):
    return translate("d1", payload, PROJECTS, "factory")


def test_comments_and_labels_become_signals():
    signal = read(comment("@ai approve 1-2"))
    assert signal.event is Event.APPROVE and signal.command.tasks == (1, 2)
    assert signal.item.parent_key == "PAY-1" and signal.source is Source.JIRA
    assert signal.actor_account_id == "ann"
    assert read(labels("x", "x ai")).event is Event.START
    assert read(labels("ai-routed", "")).event is Event.STOP
    assert read(comment("@ai start", kind="Feature")).item.kind is ItemKind.EPIC


def test_each_kind_of_ticket_has_one_way_to_start():
    for payload in (comment("@ai start"), labels("", "ai", kind="Epic")):
        signal = read(payload)
        assert signal.event is None and signal.problem is ParseProblem.WRONG_WAY_TO_START


@pytest.mark.parametrize(
    "payload",
    [
        comment("looks good to me"),
        comment("@ai approve", author="factory"),
        comment("@ai approve", author=None),
        comment("@ai approve", key="OTHER-1"),
        labels("ai", "ai x"),
        labels("ai", "ai-routed", author="factory"),
        {"webhookEvent": "jira:issue_deleted", "issue": {"key": "PAY-7"}},
        {},
    ],
)
def test_everything_else_is_ignored(payload):
    with pytest.raises(Ignored):
        read(payload)


def test_jira_documents_are_read_but_quotes_are_not():
    def para(text):
        return {"type": "paragraph", "content": [{"type": "text", "text": text}]}

    quoted = {"type": "blockquote", "content": [para("@ai approve")]}
    assert plain_text({"type": "doc", "content": [para("@ai "), para("stop")]}) == "@ai \nstop\n"
    with pytest.raises(Ignored):
        read(comment({"type": "doc", "content": [quoted, para("I disagree")]}))


class Sender:
    def __init__(self):
        self.sent, self.down = [], False
        self.checked = []

    async def recheck(self, repo):
        self.checked.append(repo)

    async def send(self, signal):
        if self.down:
            raise ConnectionError("temporal is down")
        self.sent.append(signal)


@pytest.fixture
def gateway():
    inbox, sender = MemoryInbox(), Sender()
    dispatcher = Dispatcher(inbox, sender, PROJECTS, "factory")
    app = create_app(
        inbox, dispatcher, lambda _, sign: sign == "good", lambda _, sign: sign == "github"
    )
    http = httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://gateway")
    return inbox, sender, dispatcher, http


async def post(http, payload, delivery="d1", signature="good"):
    body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    headers = {"x-hub-signature": signature, "x-atlassian-webhook-identifier": delivery}
    return await http.post("/webhooks/jira", content=body, headers=headers)


async def test_unsigned_oversized_and_unnamed_webhooks_are_refused(gateway):
    inbox, _, _, http = gateway
    assert (await post(http, comment("@ai stop"), signature="bad")).status_code == 401
    assert (await post(http, b"x" * (MAX_BODY + 1))).status_code == 413
    assert (await post(http, comment("@ai stop"), delivery="")).status_code == 400
    assert await inbox.pending(10) == []


async def test_a_repeated_webhook_is_handled_once(gateway):
    _, sender, dispatcher, http = gateway
    assert (await post(http, comment("@ai stop"))).json() == {"new": True}
    assert (await post(http, comment("@ai stop"))).json() == {"new": False}
    await dispatcher.drain()
    await post(http, comment("@ai stop"))
    await dispatcher.drain()
    assert len(sender.sent) == 1


async def test_events_wait_in_order_while_temporal_is_down(gateway):
    _, sender, dispatcher, http = gateway
    sender.down = True
    await post(http, comment("@ai approve"), "d1")
    await post(http, comment("@ai stop"), "d2")
    with pytest.raises(ConnectionError):
        await dispatcher.drain()
    sender.down = False
    await dispatcher.drain()
    assert [s.event for s in sender.sent] == [Event.APPROVE, Event.STOP]


async def test_an_unreadable_webhook_does_not_block_the_next(gateway):
    _, sender, dispatcher, http = gateway
    await post(http, b"not json", "d1")
    await post(http, b'"text"', "d2")
    await post(http, comment("@ai stop", key="PAY-x"), "d3")
    await post(http, comment("@ai stop"), "d4")
    await dispatcher.drain()
    assert [s.delivery_id for s in sender.sent] == ["comment:1"]


async def check_inbox(inbox):
    assert await inbox.put("a", b"1") and await inbox.put("b", b"2")
    assert not await inbox.put("a", b"changed")
    assert await inbox.pending(10) == [("a", b"1"), ("b", b"2")]
    await inbox.done("a")
    assert await inbox.pending(10) == [("b", b"2")]
    await inbox.reject("b", "no")
    assert await inbox.pending(10) == []
    assert not await inbox.put("a", b"1")


async def check_outages(inbox, later):
    await inbox.beat()  # the very first start isn't an outage
    await inbox.beat()
    assert await inbox.outages() == [] and not await inbox.must_wait()
    await later(50)
    await inbox.beat()
    assert await inbox.outages() == []
    await later(3600)
    await inbox.beat()
    await inbox.beat()
    (one,) = await inbox.outages()
    gone = datetime.now(UTC) - one.since
    assert gone > timedelta(minutes=59) and await inbox.must_wait()
    await inbox.caught_up(one.id)
    assert await inbox.outages() == [] and not await inbox.must_wait()
    await inbox.missed(timedelta(hours=2))
    (two,) = await inbox.outages()
    assert two.since < one.since
    # What happened first comes first, also if it was found later.
    await inbox.put("new", b"2")
    await inbox.put("missed", b"1", datetime.now(UTC) - timedelta(hours=1))
    assert [key for key, _ in await inbox.pending(10)] == ["missed", "new"]


async def test_memory_inbox():
    await check_inbox(MemoryInbox())
    inbox, start = MemoryInbox(), datetime.now(UTC) - timedelta(seconds=3650)
    clock = [start]
    inbox.now = lambda: clock[0]

    async def later(seconds):
        clock[0] += timedelta(seconds=seconds)

    await check_outages(inbox, later)


async def test_a_failed_read_is_repeated():
    class Broken:
        async def since(self, projects, moment):
            raise ConnectionError

    inbox = MemoryInbox()
    await inbox.missed(timedelta(hours=1))
    with pytest.raises(ConnectionError):
        await catch_up(inbox, Broken(), ["PAY"])
    assert len(await inbox.outages()) == 1


async def test_postgres_inbox(database_url):
    async with AsyncConnectionPool(database_url, open=False) as pool:
        inbox = PostgresInbox(pool)
        await inbox.prepare()
        await inbox.prepare()  # safe to repeat
        async with pool.connection() as db:
            await db.execute("truncate gateway.inbox, gateway.alive, gateway.outages")
        await check_inbox(inbox)

        async def later(seconds):
            async with pool.connection() as db:
                past = timedelta(seconds=seconds)
                await db.execute("update gateway.alive set at = at - %s", (past,))

        await check_outages(inbox, later)


async def test_github_webhooks_have_their_own_signature_and_only_ask_for_a_check(gateway):
    inbox, sender, dispatcher, http = gateway
    pull = {"action": "closed", "pull_request": {}, "repository": {"full_name": "shop"}}

    async def send(payload, name, signature="github"):
        headers = {"x-hub-signature-256": signature, "x-github-delivery": name}
        return await http.post("/webhooks/github", json=payload, headers=headers)

    assert (await send(pull, "1", "good")).status_code == 401  # Jira's signature isn't enough
    assert (await send(pull, "")).status_code == 400
    assert (await send(pull, "1")).status_code == 202
    await send(pull | {"action": "labeled"}, "2")
    await send(pull | {"repository": {"full_name": "other"}}, "3")
    # Someone who can sign for Jira can't pass a delivery off as one from GitHub.
    await post(http, pull, "github:4")
    await dispatcher.drain()
    assert sender.checked == ["shop"] and not sender.sent and not await inbox.pending(1)


def test_status_and_link_changes_count_only_for_our_tickets():
    moved = labels("", "")
    moved["changelog"]["items"] = [{"field": "status", "from": "1", "to": "5"}]
    with pytest.raises(Ignored):
        read(moved)
    moved["issue"]["fields"]["labels"] = ["factory-12"]
    signal = read(moved)
    assert signal.order_changed and signal.moved_from == "1" and signal.event is None
    moved["changelog"]["items"] = [{"field": "Link"}]
    assert read(moved).order_changed and read(moved).moved_from is None
