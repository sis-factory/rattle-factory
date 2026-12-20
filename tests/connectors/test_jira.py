"""Jira may do the work but lose the answer. Doing it again must not do it twice."""

import httpx
import pytest

from apps.fake_jira import OWN, FakeJira
from connectors.jira import JiraTickets
from contracts.models import ItemRef


@pytest.fixture
async def jira():
    gone = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(202)), base_url="http://hook"
    )
    fake = FakeJira(gone, "s")
    fake.add("PAY-1", "Epic", "Checkout")
    http = httpx.AsyncClient(transport=httpx.ASGITransport(fake.app), base_url="http://jira")
    return fake, JiraTickets(http)


async def test_a_repeated_comment_appears_once(jira):
    fake, tickets = jira
    for dedupe in ("a", "a", "b"):
        await tickets.comment("PAY-1", "hello", dedupe)
    assert len(fake.issues["PAY-1"]["comments"]) == 2


async def test_a_repeated_story_is_created_once(jira):
    fake, tickets = jira
    epic = ItemRef(kind="epic", team="pay", repo="shop", jira_key="PAY-1")

    async def create(dedupe):
        return await tickets.create_child(epic, "Pay by card", "With Visa.", dedupe, feature=False)

    first = await create("PAY-1:1")
    assert await create("PAY-1:1") == first
    assert await create("PAY-1:2") != first
    assert fake.issues[first]["parent"] == "PAY-1"
    assert await tickets.read(first) == "Pay by card\nWith Visa."


async def test_the_factory_checks_its_own_rights(jira):
    fake, tickets = jira
    assert await tickets.service_account_can_edit("PAY-1")
    fake.no_edit.add((OWN, "PAY-1"))
    assert not await tickets.service_account_can_edit("PAY-1")


async def test_features(jira):
    fake, tickets = jira
    epic = ItemRef(kind="epic", team="pay", repo="shop", jira_key="PAY-1")
    key = await tickets.create_child(epic, "Cards", "", "PAY-1:9", feature=True)
    assert await tickets.is_feature(key) and not await tickets.is_feature("PAY-1")
    assert await tickets.has_features("PAY-1")
    for levels in ({"Epic": 1, "Story": 0}, {"Epic": 1, "Feature": 0, "Story": 0}):
        fake.levels = levels
        assert not await tickets.has_features("PAY-1")


@pytest.mark.parametrize("turned", [False, True])
async def test_blocking_links_point_the_right_way(jira, turned):
    fake, tickets = jira
    fake.links_turned = turned  # Jira's documentation isn't clear, so both must work
    for n in (2, 3, 4):
        fake.add(f"PAY-{n}", "Story", "Pay", "PAY-1")
    plan = {"PAY-2", "PAY-3", "PAY-4"}
    for _ in range(2):  # repeating changes nothing
        await tickets.set_blockers("PAY-4", {"PAY-2", "PAY-3"}, plan - {"PAY-4"})
        assert sorted(fake.blocked_by("PAY-4")) == ["PAY-2", "PAY-3"] and len(fake.links) == 2
    fake.add("PAY-8", "Bug", "By hand")
    fake.link("PAY-8", "PAY-4", "ann")
    await tickets.set_blockers("PAY-4", {"PAY-3"}, plan - {"PAY-4"})
    assert sorted(fake.blocked_by("PAY-4")) == ["PAY-3", "PAY-8"]  # people's links stay

    fake.move("PAY-3", "ann", "5")
    assert {b.key: b.done for b in await tickets.blockers("PAY-4")} == {
        "PAY-3": True,
        "PAY-8": False,
    }
    assert {c.key: c.done for c in await tickets.children("PAY-1")}["PAY-3"]
    assert await tickets.ancestors("PAY-4") == ["PAY-1"]


async def test_moving_a_ticket_back(jira):
    fake, tickets = jira
    fake.move("PAY-1", "ann", "5")
    fake.one_way = {"1"}
    assert await tickets.is_done("PAY-1") and not await tickets.move_back("PAY-1", "1")
    fake.one_way = set()
    assert await tickets.move_back("PAY-1", "1") and not await tickets.is_done("PAY-1")
