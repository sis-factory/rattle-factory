import pytest

from contracts.models import CodeChange, FileChange
from decisions.coding import apply, may_try_again, next_task, problems, without_mentions
from decisions.order import task_branch, task_of

FILES = {"shop/a.py": "a = 1\n", "tests/test_a.py": "def test(): pass\n", "pyproject.toml": ""}


def change(*files, summary="why"):
    return CodeChange(summary=summary, files=[FileChange(path=p, content=c) for p, c in files])


@pytest.mark.parametrize(
    "files",
    [
        [("shop/a.py", "a = 2\n")],
        [("shop/b.py", "b = 1\n"), ("tests/test_b.py", "def test(): pass\n")],
        [("shop/a.py", None)],
        [("shop/a.py", "password = input()\ntoken = read_token()\n")],
    ],
)
def test_ordinary_changes_pass(files):
    assert problems(FILES, change(*files)) == []


@pytest.mark.parametrize(
    ("files", "why"),
    [
        ([], "Nothing"),
        ([("tests/test_a.py", "")], "existing test"),
        ([("tests/test_a.py", None)], "existing test"),
        ([("pyproject.toml", "x")], "how tests run"),
        ([("shop/conftest.py", "x")], "how tests run"),
        ([("../a.py", "x")], "path"),
        ([("/etc/a.py", "x")], "path"),
        ([(".github/workflows/ci.yml", "x")], "path"),
        ([("shop/../../a.py", "x")], "path"),
        ([("shop//a.py", "x")], "path"),
        ([("shop/a.py\n", "x")], "path"),
        ([("shop/c.py", None)], "doesn't exist"),
        ([("shop/a.py", "a = 1\n")], "same as before"),
        ([("shop/b.py", "1"), ("shop/b.py", "2")], "twice"),
        ([(f"shop/f{n}.py", "x") for n in range(21)], "More than 20"),
        ([("shop/b.py", "x" * 150_001)], "too large"),
        ([("shop/b.py", "-----BEGIN RSA PRIVATE KEY-----")], "password or key"),
        ([("shop/b.py", 'API_KEY = "abcdefghijklmnop"')], "password or key"),
        ([("shop/b.py", "x = 'ghp_" + "a" * 36 + "'")], "password or key"),
    ],
)
def test_changes_that_break_a_rule(files, why):
    found = problems(FILES, change(*files))
    assert any(why in one for one in found), found
    assert "abcdefghijklmnop" not in " ".join(found)


def test_a_secret_in_the_summary_counts():
    assert problems(FILES, change(("shop/b.py", "x"), summary="sk-ant-abcdefghijklm"))


def test_applying_a_change():
    after = apply(FILES, change(("shop/a.py", None), ("shop/b.py", "b")))
    assert after == {k: v for k, v in FILES.items() if k != "shop/a.py"} | {"shop/b.py": "b"}
    assert "shop/a.py" in FILES


def test_which_task_is_next():
    needs = {1: {2}, 2: set(), 3: {1}}
    assert next_task(needs, {1, 2, 3}, set(), busy=False) == 2
    assert next_task(needs, {1, 3}, {2}, busy=False) == 1
    assert next_task(needs, {1, 3}, {2}, busy=True) is None
    assert next_task(needs, {3}, {2}, busy=False) is None
    assert next_task(needs, set(), {1, 2, 3}, busy=False) is None
    assert may_try_again(1) and not may_try_again(2)


def test_names_of_task_branches():
    assert task_branch("PAY-2", 1, 1) == "task/PAY-2-1"
    assert task_branch("PAY-2", 1, 3) == "task/PAY-2-1-3"
    for attempt in (1, 2, 12):
        assert task_of(task_branch("PAY-2", 13, attempt)) == ("PAY-2", 13)
    for other in ("story/PAY-2", "task/PAY-2", "fork:task/PAY-2-1", "task/PAY-2-1-2-3"):
        assert task_of(other) is None


def test_nobody_is_mentioned():
    assert "@ai" not in without_mentions("ask @ai or @bob")
