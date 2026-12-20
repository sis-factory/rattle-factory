from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from contracts.models import JiraGrant
from contracts.ports import SignInFailed
from security.linking import create_linker
from security.openbao import MemoryPeople


class SignIn:
    def address(self, state):
        return f"http://atlassian/authorize?state={state}"

    async def finish(self, code):
        if code == "bad":
            raise SignInFailed("Atlassian didn't accept this sign-in.")
        return JiraGrant(account_id="ann", display_name="<b>Ann", refresh_token="r3fresh")


@pytest.fixture
async def browser():
    people = MemoryPeople()
    app = create_linker(SignIn(), people, secure=False)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://link"
    ) as client:
        client.people = people
        yield client


async def start(browser):
    there = await browser.get("/link/start")
    assert "HttpOnly" in there.headers["set-cookie"] and "lax" in there.headers["set-cookie"]
    return parse_qs(urlsplit(there.headers["location"]).query)["state"][0]


async def test_linking(browser):
    state = await start(browser)
    done = await browser.get("/link/done", params={"code": "c", "state": state})
    assert done.status_code == 200 and "&lt;b&gt;Ann" in done.text and "r3fresh" not in done.text
    assert "ann" in browser.people.held


async def test_a_sign_in_someone_else_started_is_refused(browser):
    assert (await browser.get("/link/done", params={"code": "c", "state": ""})).status_code == 400
    await start(browser)
    for state in ("", "guess", "é"):
        done = await browser.get("/link/done", params={"code": "c", "state": state})
        assert done.status_code == 400
    assert not browser.people.held


async def test_refused_by_the_person_or_by_atlassian(browser):
    state = await start(browser)
    assert (await browser.get("/link/done", params={"state": state})).status_code == 400
    bad = await browser.get("/link/done", params={"code": "bad", "state": state})
    assert bad.status_code == 400 and not browser.people.held
