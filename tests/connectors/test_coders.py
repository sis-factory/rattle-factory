"""The coding agents: what is sent, how answers are read, and that the sample really works."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from apps.fake_github import _demo_files
from connectors.claude_coder import ClaudeCoder
from connectors.sample_coder import SampleCoder
from contracts.models import CodeRequest, DraftTask, Level
from contracts.ports import AgentFailed
from decisions.coding import apply, problems

REQUEST = CodeRequest(
    task=DraftTask(number=1, title="List invoices"), design="d", files=_demo_files()
)


class Claude:
    def __init__(self, **answer):
        self.answer = {"problem": "", "summary": "s", "files": []} | answer

    async def ask(self, level, system, text, form, budget):
        self.level, self.text = level, text
        return form.model_validate(self.answer), "model"


def in_folder(folder, files):
    for path, text in files.items():
        Path(folder, path).parent.mkdir(parents=True, exist_ok=True)
        Path(folder, path).write_text(text)


async def test_the_sample_passes_the_rules_and_the_tests_of_the_demo_shop(tmp_path):
    files = REQUEST.files
    for _ in range(2):  # a second one for the same task is a different change
        change = await SampleCoder().change(REQUEST.model_copy(update={"files": files}), None)
        assert problems(files, change) == []
        files = apply(files, change)
    in_folder(tmp_path, files)
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    ran = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True)  # noqa: ASYNC221
    assert "4 passed" in ran.stdout, ran.stdout


async def test_claude_gets_the_code_and_returns_whole_files():
    claude = Claude(files=[{"path": "a.py", "content": "x"}, {"path": "b.py", "content": None}])
    change = await ClaudeCoder(claude, Level.HIGH).change(REQUEST, None)
    assert [(f.path, f.content) for f in change.files] == [("a.py", "x"), ("b.py", None)]
    assert change.made_by == "model" and claude.level is Level.HIGH
    sent = json.loads(claude.text)
    assert sent.keys() == {"task", "design", "files", "previous", "feedback"}
    assert "shop/basket.py" in sent["files"]


@pytest.mark.parametrize("answer", [{"problem": "no such module"}, {}])
async def test_claude_can_say_that_it_cannot(answer):
    with pytest.raises(AgentFailed, match="couldn't do this task"):
        await ClaudeCoder(Claude(**answer), Level.HIGH).change(REQUEST, None)
