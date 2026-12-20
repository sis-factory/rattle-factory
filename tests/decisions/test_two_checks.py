import pytest

from contracts.models import AccessFacts, PermissionDecision, Reason
from contracts.states import EpicState, Event, StoryState, TaskState
from decisions.two_checks import ANSWERS, both, question

YES = PermissionDecision(allowed=True, reason=Reason.ALLOWED)
NO = PermissionDecision(allowed=False, reason=Reason.MISSING_ROLE, detail="why")


def test_only_two_times_yes_is_yes():
    assert both(YES, Reason.ALLOWED) == YES
    for python in (YES, NO):
        for rattle in (None, *Reason):
            if (python, rattle) != (YES, Reason.ALLOWED):
                assert not both(python, rattle).allowed


def test_what_people_are_told():
    assert both(NO, Reason.MISSING_ROLE) == NO
    assert both(NO, None) == NO
    assert both(YES, None).reason is Reason.DECIDER_SILENT
    assert both(YES, Reason.MISSING_ROLE).reason is Reason.DECIDERS_DISAGREE
    assert both(NO, Reason.ALLOWED).reason is Reason.DECIDERS_DISAGREE


@pytest.mark.parametrize(
    ("true", "state", "event", "direct", "asked"),
    [
        (["linked", "enabled"], EpicState.PLAN_TO_APPROVE, None, False, "1100000000000eoa"),
        (["jira_linked"], StoryState.TO_ACCEPT, Event.ACCEPT, True, "0000001000001saj"),
        (["can_edit_ticket"], TaskState.REOPENING, Event.ANSWER, False, "0000000100000trg"),
        (["can_write_repo"], StoryState.PAUSED, Event.MERGED, False, "0000000000100sot"),
    ],
)
def test_questions(true, state, event, direct, asked):
    names = set(AccessFacts.model_fields) - {"roles"}
    facts = AccessFacts(roles=["architect"], **{name: name in true for name in names})
    with_architect = asked[:3] + "1" + asked[4:]
    assert question(facts, state, event, direct=direct) == with_architect


def test_every_answer_is_a_different_reason():
    assert len(set(ANSWERS.values())) == len(ANSWERS) == 8
