"""Branches, and the order in which work may be finished and merged. Pure.

An epic or a feature has a branch ``feature/<key>``; a story has ``story/<key>``. Each starts from
the branch of its parent and is merged back into it, and the topmost goes into the main branch.
"""

from collections.abc import Sequence

from contracts.states import ItemKind

CHECK = "factory/order"
_PREFIX = {ItemKind.EPIC: "feature/", ItemKind.STORY: "story/"}


def branch_of(kind: ItemKind, key: str) -> str:
    return _PREFIX[kind] + key


def ticket_of(branch: str) -> tuple[ItemKind, str] | None:
    for kind, prefix in _PREFIX.items():
        if branch.startswith(prefix):
            return kind, branch.removeprefix(prefix)
    return None


def base_of(parents: Sequence[str], main: str) -> str:
    """``parents`` are the epics and features above a ticket, the nearest first."""
    return branch_of(ItemKind.EPIC, parents[0]) if parents else main


def may_merge(base: str, right_base: str, waits_for: Sequence[str]) -> tuple[bool, str]:
    if base != right_base:
        return False, f"This must be merged into {right_base}"
    if waits_for:
        return False, f"Must be merged first: {', '.join(waits_for)}"
    return True, "Everything before this is merged"
