import json
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from apps.export_schemas import OUT, documents
from contracts.models import StateChange

GOOD = {
    "event_id": str(uuid4()),
    "correlation_id": str(uuid4()),
    "occurred_at": "2026-12-20T10:00:00Z",
    "item": {"kind": "story", "team": "pay", "repo": "shop", "jira_key": "PAY-7"},
    "from_state": "story.waiting",
    "to_state": "story.designing",
    "trigger": "start",
    "source": "jira",
    "performed_by": "software-factory",
    "decision": {"allowed": True, "reason": "allowed"},
    "workflow_id": "ticket-PAY-7",
    "run_id": "r1",
}


def test_a_good_change_carries_the_diagram_numbers():
    change = StateChange.model_validate(GOOD)
    assert (change.from_number, change.to_number) == (3, 4)
    assert StateChange.model_validate_json(change.model_dump_json()) == change


@pytest.mark.parametrize(
    "bad",
    [
        {"to_state": "story.done"},
        {"to_state": "task.coding"},
        {"to_number": 9},
        {"resume_stack": ["task.coding"]},
        {"decision": {"allowed": False, "reason": "missing_role"}},
        {"decision": {"allowed": True, "reason": "missing_role"}},
        {"occurred_at": "2026-12-20T10:00:00"},
        {"item": GOOD["item"] | {"jira_key": "PAY-7; drop table"}},
        {"surprise": 1},
    ],
)
def test_impossible_changes_cannot_be_recorded(bad):
    with pytest.raises(ValidationError):
        StateChange.model_validate(GOOD | bad)


def test_published_schemas_match_the_models():
    for name, text in documents().items():
        assert json.loads((Path(OUT) / name).read_text()) == json.loads(text), (
            "run: uv run python -m apps.export_schemas"
        )
