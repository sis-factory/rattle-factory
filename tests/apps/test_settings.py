import json

import pytest
from pydantic import ValidationError

from apps.settings import Settings
from contracts.models import Level, WorkRules


def test_levels():
    usual = Settings({"ARCHITECT_MODEL": ""}).levels
    assert (usual.requirements, usual.architect, usual.reopening) == ("high", "high", "cheap")
    assert Settings({"ARCHITECT_MODEL": "cheap"}).levels.architect is Level.CHEAP


@pytest.mark.parametrize("value", ["opus", "claude-opus-5-5", "HIGH", "fable"])
def test_no_other_model_can_be_asked_for(value):
    with pytest.raises(SystemExit, match="must be cheap or high"):
        _ = Settings({"REQUIREMENTS_MODEL": value}).levels


def test_the_description_never_shows_the_key():
    assert "sample" in Settings({}).describe_agents()
    text = Settings({"ANTHROPIC_API_KEY": "sk-secret"}).describe_agents()
    assert "claude-sonnet-5-5" in text and "sk-secret" not in text


def projects(teams, **projects):
    return Settings({"TEAMS": json.dumps(teams), "PROJECTS": json.dumps(projects)}).projects


def test_rules_of_a_team_and_of_a_project():
    web = {"team": "web", "repo": "shop"}
    assert Settings({"PROJECTS": json.dumps({"A": web})}).projects["A"].rules == WorkRules()
    usual = WorkRules()
    assert not usual.epics_into_features and usual.stories_into_tasks
    assert (usual.max_cost_high, usual.max_cost_cheap) == (5, 1)

    team = {"epics_into_features": True, "max_cost_high": 2.5}
    both = projects({"web": team}, A=web, B=web | {"rules": {"max_cost_high": 8}})
    assert both["A"].rules == WorkRules(epics_into_features=True, max_cost_high="2.5")
    assert both["B"].rules == WorkRules(epics_into_features=True, max_cost_high=8)


def test_mistakes_in_rules_stop_the_start():
    web = {"team": "web", "repo": "shop"}
    for wrong in ({"max_cost": 5}, {"max_cost_high": 0}, {"stories_into_tasks": "perhaps"}):
        with pytest.raises(ValidationError):
            projects({"web": wrong}, A=web)
    with pytest.raises(SystemExit, match="unknown teams: wbe"):
        projects({"wbe": {}}, A=web)
