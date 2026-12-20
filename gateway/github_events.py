"""Which GitHub webhooks matter. The only place that knows what their payloads look like."""

from collections.abc import Iterable, Mapping
from typing import Any

from gateway.jira_events import Ignored

_ACTIONS = {"opened", "reopened", "synchronize", "edited", "closed", "ready_for_review"}


def repo_to_check(payload: Mapping[str, Any], repos: Iterable[str]) -> str:
    """The repository whose pull requests changed, so that their order is checked again."""
    if "pull_request" not in payload or payload.get("action") not in _ACTIONS:
        raise Ignored("nothing in this event concerns the factory")
    repo = str((payload.get("repository") or {}).get("full_name"))
    if repo not in set(repos):
        raise Ignored("the repository is not onboarded")
    return repo
