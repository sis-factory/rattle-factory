"""What may become of a change that an agent wrote. Pure: files and results in, answers out."""

import re
from collections.abc import Mapping, Set

from contracts.models import CodeChange

MOST_FILES = 20
MOST_CHANGED = 150_000  # characters in all changed files together
TRIES = 2  # how often the agent may try before a person is asked

_PATH = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.\-]*(/[A-Za-z0-9_][A-Za-z0-9_.\-]*)*")
# These decide which tests run and how, so changing one could make a bad change look good.
_TEST_SETUP = {"conftest.py", "pytest.ini", "tox.ini", "setup.cfg", "pyproject.toml"}
_SECRET = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|\bsk-ant-[A-Za-z0-9_\-]{10,}"
    r"|\b(?:ghp|gho|ghs|ghu|ghr)_[A-Za-z0-9]{20,}"
    r"|\bgithub_pat_[A-Za-z0-9_]{20,}"
    r"|\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"
    r"|\beyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\."
    r"|(?i:password|passwd|secret|token|api_?key)[\"']?\s*[:=]\s*[\"'][^\"'\s]{12,}[\"']"
)


def next_task(
    needs: Mapping[int, Set[int]], waiting: Set[int], merged: Set[int], busy: bool
) -> int | None:
    """One task at a time, the lowest number first, and only when all it needs is merged."""
    if busy:
        return None
    return min((n for n in waiting if needs.get(n, set()) <= merged), default=None)


def is_test(path: str) -> bool:
    folders, name = path.split("/")[:-1], path.split("/")[-1]
    return "tests" in folders or name.startswith("test_") or name.endswith("_test.py")


def problems(files: Mapping[str, str], change: CodeChange) -> list[str]:
    """Why this change may not go on. The texts never repeat a secret that was found."""
    found = []
    if not change.files:
        found.append("Nothing was changed.")
    if len(change.files) > MOST_FILES:
        found.append(f"More than {MOST_FILES} files were changed.")
    if sum(len(f.content or "") for f in change.files) > MOST_CHANGED:
        found.append("The change is too large for one review.")
    paths = [f.path for f in change.files]
    if len(paths) != len(set(paths)):
        found.append("A file was changed twice.")
    for one in change.files:
        if not _PATH.fullmatch(one.path):
            found.append("A file has a path that isn't allowed.")
        elif one.path.split("/")[-1].lower() in _TEST_SETUP:
            found.append(f"{one.path} decides how tests run, so it may not be changed.")
        elif is_test(one.path) and one.path in files:
            found.append(f"{one.path} is an existing test, so it may not be changed.")
        elif one.content is None and one.path not in files:
            found.append(f"{one.path} doesn't exist, so it can't be deleted.")
        elif one.content is not None and files.get(one.path) == one.content:
            found.append(f"{one.path} is the same as before.")
    if any(_SECRET.search(t) for t in (change.summary, *(f.content or "" for f in change.files))):
        found.append("It contains something that looks like a password or key.")
    return found


def apply(files: Mapping[str, str], change: CodeChange) -> dict[str, str]:
    after = dict(files)
    for one in change.files:
        if one.content is None:
            after.pop(one.path, None)
        else:
            after[one.path] = one.content
    return after


def may_try_again(failed: int) -> bool:
    return failed < TRIES


def without_mentions(text: str) -> str:
    """So that text from an agent can't notify people, or give the factory a command."""
    return text.replace("@", "@\u200b")
