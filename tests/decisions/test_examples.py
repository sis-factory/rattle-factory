"""The same example files will test the Rattle version."""

import json
from pathlib import Path

import pytest
from pydantic import TypeAdapter

from contracts.models import AccessFacts, Snapshot
from contracts.states import MOVES, WAITS_FOR_PERSON, EpicState, Event, State, StoryState, TaskState
from decisions.commands import parse, replies_for
from decisions.moves import next_state, select_tasks
from decisions.permissions import decide

ROOT = Path(__file__).parents[2] / "decisions" / "examples"
STATE: TypeAdapter[State] = TypeAdapter(EpicState | StoryState | TaskState)


def load(name: str):
    return [
        pytest.param(row, id=row.get("name") or repr(row.get("text")))
        for row in json.loads((ROOT / f"{name}.json").read_text())
    ]


@pytest.mark.parametrize("row", load("commands"))
def test_commands(row):
    result = parse(row["text"])
    if "problem" in row:
        assert result.problem == row["problem"] and result.command is None
    else:
        assert result.command is not None, result.problem
        assert result.command.verb == row["verb"]
        assert list(result.command.tasks) == row.get("tasks", [])
        assert result.command.text == row.get("body", "")


@pytest.mark.parametrize("row", load("moves"))
def test_moves(row):
    now = Snapshot(state=row["from"], resume_stack=row.get("stack", []))
    target = STATE.validate_python(row["target"]) if "target" in row else None
    after = next_state(now, Event(row["event"]), target)
    if row["to"] is None:
        assert after is None
    else:
        assert after == Snapshot(state=row["to"], resume_stack=row.get("to_stack", []))


@pytest.mark.parametrize("row", load("permissions"))
def test_permissions(row):
    facts = AccessFacts(
        roles=row["roles"],
        **{name: row.get(name, True) for name in AccessFacts.model_fields if name != "roles"},
    )
    assert (
        decide(
            facts,
            STATE.validate_python(row["state"]),
            Event(row["event"]),
            direct=row.get("direct", False),
        ).reason
        == row["reason"]
    )


@pytest.mark.parametrize("row", load("tasks"))
def test_tasks(row):
    starts = select_tasks(
        row["total"], frozenset(row["approved"]), frozenset(row["merged"]), tuple(row["requested"])
    )
    assert (list(starts) if starts is not None else None) == row["starts"]


def test_every_state_that_waits_for_a_person_tells_them_what_to_write():
    assert all(replies_for(state) for state in WAITS_FOR_PERSON)


def test_moves_never_cross_between_epics_stories_and_tasks():
    for (start, _), ends in MOVES.items():
        assert all(type(start) is type(end) for end in ends)


def test_pause_and_resume_return_to_exactly_the_same_place():
    for state, event in MOVES:
        if event is Event.STOP:
            now = Snapshot(state=state, resume_stack=())
            paused = next_state(now, Event.STOP)
            assert paused and next_state(paused, Event.RESUME) == now
