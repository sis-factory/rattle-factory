"""Asks the Rattle program every question for every state and event, through the same words that the
factory uses, and compares it with Python. Takes the command that starts the program:

    python rattle/compare_with_python.py podman run -i --rm IMAGE /app/rattle/permissions
"""

import subprocess
import sys
from itertools import product
from multiprocessing import Pool
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))
from contracts.models import AccessFacts, Role  # noqa: E402
from contracts.states import EpicState, Event, StoryState, TaskState  # noqa: E402
from decisions.permissions import decide  # noqa: E402
from decisions.two_checks import ANSWERS, question  # noqa: E402

BITS = "".join
LINES = [BITS(bits) + BITS(rest) for rest in product("est", "rao", "abcdefghijklmnopqrst") for bits in product("01", repeat=13)]
ROLES = (Role.DEVELOPER, Role.ARCHITECT, Role.PRODUCT_OWNER, Role.ADMIN)
NAMES = [name for name in AccessFacts.model_fields if name != "roles"]
told = {}


def prepare(answers):
    told.update(zip(LINES, answers))


def check(state):
    count, wrong = 0, []
    for roles in product((False, True), repeat=4):
        for rest in product((False, True), repeat=len(NAMES)):
            facts = AccessFacts(roles=[r for r, has in zip(ROLES, roles) if has], **dict(zip(NAMES, rest)))
            for event, direct in product([None, *Event], (False, True)):
                count += 1
                answer = told[question(facts, state, event, direct=direct)]
                if ANSWERS[answer] is not decide(facts, state, event, direct=direct).reason:
                    wrong.append((state, event, direct, facts, answer))
    return count, len(wrong), wrong[:1]


if __name__ == "__main__":
    ran = subprocess.run(sys.argv[1:], input="\n".join(LINES) + "\n", capture_output=True, text=True, check=True)
    lines = ran.stdout.splitlines()
    assert len(lines) == len(LINES) and all(a[:-1] == f"{q}=" for q, a in zip(LINES, lines)), "answers don't fit the questions"
    with Pool(6, prepare, ("".join(a[-1] for a in lines),)) as pool:
        found = pool.map(check, [*EpicState, *StoryState, *TaskState], 1)
    different = sum(f[1] for f in found)
    print(f"{len(lines):,} questions asked; {sum(f[0] for f in found):,} cases compared; {different} different")
    print(*[f[2][0] for f in found if f[2]][:3], sep="\n")
    sys.exit(different > 0)
