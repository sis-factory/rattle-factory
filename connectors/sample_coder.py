"""Stands in for the coding agent when no Claude key is set. It adds the same small piece of code,
with a test, for every task."""

from contracts.models import CodeChange, CodeRequest, FileChange
from contracts.ports import Budget


class SampleCoder:
    sends_code_away = False

    async def change(self, request: CodeRequest, budget: Budget) -> CodeChange:
        name = f"sample_{request.task.number}"
        n = 1
        while f"{name}_{n}.py" in request.files:
            n += 1
        name = f"{name}_{n}"
        code = f'"""Sample code, not written by AI."""\n\n\ndef number() -> int:\n    return {n}\n'
        test = f"import {name}\n\n\ndef test_number():\n    assert {name}.number() == {n}\n"
        return CodeChange(
            summary=f"Sample change for “{request.task.title}”, not written by AI.",
            files=(
                FileChange(path=f"{name}.py", content=code),
                FileChange(path=f"tests/test_{name}.py", content=test),
            ),
            made_by="sample",
        )
