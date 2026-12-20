from contracts.models import Continue
from contracts.states import MOVES, EpicState, Event, ItemKind, StoryState
from decisions.reopening import questions_for, reopen_at


def test_only_possible_places_are_chosen():
    story = ItemKind.STORY
    keep, back = Continue.KEEP_DESIGN, Continue.SEND_BACK
    yes = {"has_design": True, "has_epic": True}
    no = {"has_design": False, "has_epic": False}
    assert reopen_at(story, keep, **yes) is StoryState.TASKS_TO_APPROVE
    assert reopen_at(story, back, **yes) is StoryState.SENT_BACK
    assert reopen_at(story, keep, **no) is reopen_at(story, back, **no) is StoryState.DESIGNING
    assert reopen_at(story, Continue.PLAN_AGAIN, **yes, direct=True) is StoryState.IN_DELIVERY
    for wanted in Continue:
        assert reopen_at(ItemKind.EPIC, wanted, **yes) is EpicState.DRAFTING_PLAN
        assert reopen_at(story, wanted, **yes) in MOVES[StoryState.REOPENING, Event.CONFIRM]


def test_there_are_always_questions():
    assert len(questions_for(ItemKind.EPIC)) == len(questions_for(ItemKind.STORY)) == 5
