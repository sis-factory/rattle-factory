"""The connection to the Rattle program, with small Python programs in its place. The real one
runs only on Linux, where ./cluster check asks it everything."""

import asyncio
import sys
import time

import pytest

from connectors.rattle_rules import RattleRules
from contracts.models import AccessFacts, Reason
from contracts.states import Event, TaskState

FACTS = AccessFacts(
    roles=["developer"],
    **{name: True for name in AccessFacts.model_fields if name != "roles"},
)
GOOD = "for line in sys.stdin: print(line.strip() + '=0', flush=True)"


def rules(program, seconds=5.0):
    return RattleRules([sys.executable, "-c", f"import sys, time\n{program}"], seconds)


async def ask(it):
    return await it.decide(FACTS, TaskState.CODING, Event.CHANGE_CODE, direct=False)


async def test_many_questions_use_one_program():
    it = rules(GOOD)
    assert await asyncio.gather(*(ask(it) for _ in range(20))) == [Reason.ALLOWED] * 20
    first = it._running
    await ask(it)
    assert it._running is first
    first.kill()
    await first.wait()
    assert await ask(it) is Reason.ALLOWED  # a new one was started
    await it.close()
    assert it._running is None


@pytest.mark.parametrize(
    "program",
    [
        "time.sleep(60)",
        "sys.exit(1)",
        "for line in sys.stdin: print('0', flush=True)",
        "for line in sys.stdin: print('1' * 13 + 'toa=0', flush=True)",  # another question's
        "for line in sys.stdin: print(line.strip() + '=?', flush=True)",
        "for line in sys.stdin: print(line.strip() + '=00', flush=True)",
        "for line in sys.stdin: print('x' * 200000, flush=True)",
        "for line in sys.stdin: sys.stdout.buffer.write(b'\\xff\\n'); sys.stdout.flush()",
    ],
)
async def test_no_answer_that_can_be_trusted(program):
    began = time.monotonic()
    assert await ask(rules(program, 1.0)) is None
    assert time.monotonic() - began < 5


async def test_no_program():
    assert await ask(RattleRules(["/nothing/here"])) is None


async def test_a_question_that_was_given_up_leaves_nothing_behind():
    it = rules("time.sleep(0.3)\n" + GOOD)
    asking = asyncio.create_task(ask(it))
    await asyncio.sleep(0.1)
    asking.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asking
    assert it._running is None
    assert await ask(it) is Reason.ALLOWED
    await it.close()
