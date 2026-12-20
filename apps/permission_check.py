"""Asks the real Rattle program everything that can be asked and compares it with Python.
Used by ./cluster check."""

import asyncio
import contextlib
import logging
import os
import signal
import subprocess
from itertools import product
from pathlib import Path

from apps.settings import Settings
from connectors.rattle_rules import RattleRules
from contracts.models import AccessFacts, Reason, Role
from contracts.states import EpicState, Event, State, StoryState, TaskState
from decisions.permissions import decide
from decisions.two_checks import ANSWERS, question

# One state for each difference that the rules know. rattle/compare_with_python.py does them all.
STATES: tuple[State, ...] = (
    EpicState.REOPENING,
    EpicState.PLAN_TO_APPROVE,
    StoryState.REOPENING,
    StoryState.TO_ACCEPT,
    StoryState.DESIGNING,
    TaskState.REOPENING,
    TaskState.CODING,
)
_YES = (False, True)


def every_facts() -> list[AccessFacts]:
    names = [name for name in AccessFacts.model_fields if name != "roles"]
    return [
        AccessFacts(
            roles=frozenset(role for role, has in zip(Role, roles, strict=True) if has),
            **dict(zip(names, rest, strict=True)),
        )
        for roles in product(_YES, repeat=len(Role))
        for rest in product(_YES, repeat=len(names))
    ]


def compare(program: str) -> int:
    count, everyone = 0, every_facts()
    # In small portions, as this shares its memory with the worker.
    for state, one in product(STATES, (None, *Event)):
        cases = list(product((one,), _YES, everyone))
        asked = [question(facts, state, event, direct=d) for event, d, facts in cases]
        ran = subprocess.run(  # noqa: S603 - our own program
            [program], input="\n".join(asked) + "\n", capture_output=True, text=True, check=True
        )
        told = ran.stdout.split("\n")
        if len(told) != len(asked) + 1:
            raise SystemExit(f"FAILED: {len(asked)} questions, {len(told) - 1} answers")
        for (event, direct, facts), line, answer in zip(cases, asked, told[:-1], strict=True):
            wanted = decide(facts, state, event, direct=direct).reason
            if answer[:-1] != f"{line}=" or ANSWERS.get(answer[-1]) is not wanted:
                raise SystemExit(f"FAILED: {state} {event} {facts}: {answer}, Python: {wanted}")
        count += len(cases)
    return count


async def interruptions(program: str) -> None:
    facts = every_facts()[-1]  # may do everything

    async def ask(rules: RattleRules) -> Reason | None:
        return await rules.decide(facts, TaskState.CODING, Event.CHANGE_CODE, direct=False)

    rules = RattleRules([program])
    many = await asyncio.gather(*(ask(rules) for _ in range(500)))
    if set(many) != {Reason.ALLOWED}:
        raise SystemExit(f"FAILED: {set(many)}")
    kill_own(program)
    if await ask(rules) is not Reason.ALLOWED:
        raise SystemExit("FAILED: the program didn't come back after it was killed")
    await rules.close()
    if await ask(RattleRules(["/nothing/here"])) is not None:
        raise SystemExit("FAILED: an answer without a program")


def kill_own(program: str) -> None:
    """Ends only this check's own child, not the one of the worker."""
    for one in Path("/proc").glob("[0-9]*"):
        with contextlib.suppress(OSError):
            mine = f"PPid:\t{os.getpid()}\n" in (one / "status").read_text()
            if mine and program.encode() in (one / "cmdline").read_bytes():
                os.kill(int(one.name), signal.SIGKILL)
                return
    raise SystemExit("FAILED: the program wasn't running")


def main() -> None:
    program = Settings().rules_program
    print(f"  Rattle and Python agree on {compare(program):,} questions", flush=True)
    logging.disable()  # the next errors are wanted
    asyncio.run(interruptions(program))
    print("  it comes back after a crash, and without it nothing is allowed")


if __name__ == "__main__":
    main()
