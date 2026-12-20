"""Which state comes next. Pure: the diagram in contracts.states is the only source."""

from contracts.models import Snapshot
from contracts.states import MOVES, REMEMBERS, Event, State

_RETURNS = {
    Event.CONTEXT_RESTORED, Event.RESUME, Event.RETRY, Event.RESTART, Event.REPLY_POSTED,
}  # fmt: skip


def next_state(now: Snapshot, event: Event, target: State | None = None) -> Snapshot | None:
    """The new position, or None if the diagram has no such move.

    ``target`` is needed only where one event can lead to several states.
    """
    allowed = MOVES.get((now.state, event))
    if not allowed:
        return None
    if event in REMEMBERS:
        (to,) = allowed
        return Snapshot(state=to, resume_stack=(*now.resume_stack, now.state))
    if event in _RETURNS and now.resume_stack:
        to = now.resume_stack[-1]
        return Snapshot(state=to, resume_stack=now.resume_stack[:-1]) if to in allowed else None
    if len(allowed) > 1:
        return Snapshot(state=target) if target in allowed else None
    (to,) = allowed
    keep = now.resume_stack if event is Event.ANSWER else ()
    return Snapshot(state=to, resume_stack=keep)


def select_tasks(
    total: int, approved: frozenset[int], merged: frozenset[int], requested: tuple[int, ...]
) -> tuple[int, ...] | None:
    """The tasks an approval starts. An empty request means every remaining task.

    None means refused: a number does not exist, or an earlier batch is not merged yet.
    """
    if approved - merged:
        return None
    remaining = set(range(1, total + 1)) - approved
    wanted = set(requested) or remaining
    return tuple(sorted(wanted)) if wanted and wanted <= remaining else None
