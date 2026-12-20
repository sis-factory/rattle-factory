"""Asking Jira as a person, including that every use replaces the stored sign-in."""

import asyncio
from dataclasses import replace

import httpx
import pytest

from apps.fake_jira import CLOUD_ID, FakeJira
from connectors.atlassian import Atlassian, AtlassianApp, JiraAccess
from contracts.models import JiraGrant
from contracts.ports import NotLinked, SignInFailed
from security.openbao import MemoryPeople

APP = AtlassianApp(
    "id", "secret", CLOUD_ID, "http://link/link/done", "http://jira", "http://jira", "http://jira"
)


@pytest.fixture
async def world():
    fake = FakeJira(httpx.AsyncClient(), "s")
    fake.add("PAY-1", "Epic", "Checkout")
    http = httpx.AsyncClient(transport=httpx.ASGITransport(fake.app))
    people = MemoryPeople()
    grant = JiraGrant(account_id="ann", display_name="Ann", refresh_token=fake.grant("ann"))
    await people.save(grant)
    return fake, http, people


async def test_rights_are_those_of_the_person(world):
    fake, http, people = world
    access = JiraAccess(Atlassian(http, APP), people)
    assert await access.can_edit("PAY-1", "ann") and await access.can_create("PAY-1", "ann")
    fake.no_edit.add(("ann", "PAY-1"))
    fake.no_create.add("ann")
    assert not await access.can_edit("PAY-1", "ann")
    assert not await access.can_create("PAY-1", "ann")
    assert await access.can_view("PAY-1", "ann")
    fake.no_view.add(("ann", "PAY-1"))
    assert not await access.can_view("PAY-1", "ann")
    with pytest.raises(NotLinked):
        await access.can_view("PAY-1", "olu")


async def test_the_stored_sign_in_is_replaced_and_survives_restarts(world):
    fake, http, people = world
    for _ in range(3):  # a new worker each time
        access = JiraAccess(Atlassian(http, APP), people)
        await asyncio.gather(*(access.can_edit("PAY-1", "ann") for _ in range(5)))
        assert people.held["ann"][0].refresh_token in fake.refresh
    assert len(fake.access) == 3  # five questions at once need only one new token


async def test_two_workers_at_once(world):
    _, http, people = world
    workers = [JiraAccess(Atlassian(http, APP), people) for _ in range(2)]
    assert await asyncio.gather(*(w.can_edit("PAY-1", "ann") for w in workers)) == [True, True]


async def test_the_wrong_site_is_refused(world):
    fake, http, _ = world
    fake.codes["c"] = "ann"
    with pytest.raises(SignInFailed, match="choose the Jira site"):
        await Atlassian(http, replace(APP, cloud_id="other")).finish("c")
    with pytest.raises(SignInFailed, match="didn't accept"):
        await Atlassian(http, APP).finish("used")
