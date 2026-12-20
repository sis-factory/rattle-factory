import httpx
import pytest

from apps.fake_github import FakeGitHub
from connectors.github import GitHub
from contracts.models import CodeChange, FileChange
from contracts.ports import AgentFailed
from decisions.order import CHECK

REPO = "acme/shop"


@pytest.fixture
async def github():
    gone = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(202)), base_url="http://hook"
    )
    fake = FakeGitHub(gone, "s")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(fake.app), base_url="http://github"
    ) as http:
        yield fake, GitHub(http)


async def test_branches(github):
    fake, code = github
    await code.ensure_branch(REPO, "feature/PAY-1", "main")
    branches = fake.repo(REPO)["branches"]
    assert branches["feature/PAY-1"] == branches["main"]
    branches["feature/PAY-1"] = "1" * 40  # work that is there is never reset
    await code.ensure_branch(REPO, "feature/PAY-1", "main")
    assert branches["feature/PAY-1"] == "1" * 40
    with pytest.raises(RuntimeError, match="no branch gone"):
        await code.ensure_branch(REPO, "story/PAY-2", "gone")


async def test_pull_requests_and_checks(github):
    fake, code = github
    fake.repo(REPO)["branches"] |= {f"b{n}": "0" * 40 for n in range(101)}
    for n in range(101):
        fake.pull(REPO, f"b{n}", "main")
    pulls = await code.open_pulls(REPO)
    assert len(pulls) == 101
    fake.repo(REPO)["pulls"][0]["head"]["repo"] = {"full_name": "stranger/shop"}
    assert (await code.open_pulls(REPO))[0].head == "fork:b0"

    sha = pulls[1].sha
    for ok, why in ((False, "wait"), (False, "wait"), (True, "x" * 200), (True, "x" * 200)):
        await code.set_check(REPO, sha, ok, why)
    assert [s["state"] for s in fake.repo(REPO)["statuses"][sha]] == ["failure", "success"]


async def test_merging_needs_the_check(github):
    fake, code = github
    await code.protect(REPO)
    await code.protect(REPO)
    assert len(fake.repo(REPO)["rulesets"]) == 1
    await code.ensure_branch(REPO, "story/PAY-2", "main")
    pull = fake.pull(REPO, "story/PAY-2", "main")
    with pytest.raises(Exception, match=CHECK):
        fake.merge(REPO, 1)
    assert not await code.was_merged(REPO, "story/PAY-2")
    await code.set_check(REPO, pull["head"]["sha"], True, "ok")
    fake.merge(REPO, 1)
    assert await code.was_merged(REPO, "story/PAY-2")
    assert not await code.was_merged(REPO, "story/PAY-3")


async def test_a_change_becomes_a_commit_and_a_pull_request(github):
    fake, code = github
    start = await code.tip(REPO, "main")
    files = await code.files(REPO, start)
    assert files["shop/__init__.py"] and "tests/test_shop.py" in files
    edits = (("shop/basket.py", None), ("shop/new.py", "é = 1\n"), ("README.md", "new\n"))
    change = CodeChange(summary="s", files=[FileChange(path=p, content=c) for p, c in edits])
    made = await code.commit(REPO, start, change, "message")
    assert await code.tip(REPO, "main") == start  # nothing points to it yet
    await code.new_branch(REPO, "task/PAY-2-1", made)
    after = await code.files(REPO, made)
    assert after["shop/new.py"] == "é = 1\n" and after["README.md"] == "new\n"
    assert "shop/basket.py" not in after and len(after) == len(files)

    assert await code.find_pull(REPO, "task/PAY-2-1") is None
    pull = await code.open_pull(REPO, "task/PAY-2-1", "main", "title", "text")
    assert await code.find_pull(REPO, "task/PAY-2-1") == pull and pull.sha == made
    fake.repo(REPO)["branches"]["main"] = fake._add(REPO, files | {"other.py": "o"}, start)
    fake.merge(REPO, pull.number)
    merged = await code.files(REPO, await code.tip(REPO, "main"))
    assert "other.py" in merged and "shop/new.py" in merged and "shop/basket.py" not in merged
    assert (await code.closed_pulls(REPO))[0].merged


async def test_a_large_repository_is_refused(github, monkeypatch):
    _, code = github
    monkeypatch.setattr("connectors.github.MOST_BYTES", 10)
    with pytest.raises(AgentFailed, match="too large"):
        await code.files(REPO, await code.tip(REPO, "main"))
