"""Read an @ai message. Pure: text in, answer out.

A short command only counts when it stands alone, so "@ai cancel the retry logic here" is a
message for the agent and never cancels the task.
"""

import re

from contracts.models import Command, ParseProblem, ParseResult, Verb
from contracts.states import EpicState, Event, State, StoryState, TaskState

_TAG = re.compile(r"@ai(?=$|[\s:,])[\s:,]*", re.IGNORECASE)
_TASKS = re.compile(r"(?:tasks?\s+)?([0-9][0-9\s,\-]*)", re.IGNORECASE)
_RANGE = re.compile(r"([0-9]{1,3})(?:\s*-\s*([0-9]{1,3}))?")
_ALONE = {
    Verb.START, Verb.ACCEPT, Verb.STOP, Verb.RESUME, Verb.RETRY, Verb.RESTART,
    Verb.REDESIGN, Verb.CANCEL, Verb.REOPEN, Verb.CONFIRM, Verb.STATUS,
}  # fmt: skip
_NEEDS_TEXT = {Verb.CHANGES, Verb.SEND_BACK, Verb.ANSWER}


def parse(text: str) -> ParseResult:
    tag = _TAG.match(text.strip())
    if not tag:
        return ParseResult(problem=ParseProblem.NOT_A_COMMAND)
    body = text.strip()[tag.end() :].strip()
    if not body:
        return ParseResult(problem=ParseProblem.EMPTY)

    words = body.split(maxsplit=1)
    first, rest = words[0].lower().rstrip(".!:,"), words[1].strip() if len(words) > 1 else ""
    if first == "send" and rest.lower().split(maxsplit=1)[:1] in (["back"], ["back:"]):
        first, rest = "send_back", rest[4:].lstrip(": ").strip()
    message = ParseResult(command=Command(verb=Verb.MESSAGE, text=body))
    if first not in set(Verb) or first == Verb.MESSAGE:
        return message

    verb = Verb(first)
    if verb in _ALONE:
        return message if rest else ParseResult(command=Command(verb=verb))
    if verb in _NEEDS_TEXT:
        if not rest:
            return ParseResult(problem=ParseProblem.REASON_REQUIRED)
        return ParseResult(command=Command(verb=verb, text=rest))
    if verb is Verb.REJECT:
        return ParseResult(command=Command(verb=verb, text=rest))

    # approve, approve 1-2, approve tasks 1, 3-4
    if not rest:
        return ParseResult(command=Command(verb=verb))
    listed = _TASKS.fullmatch(rest.rstrip(".!"))
    if not listed:
        digits = rest[0].isdigit() or rest.lower().startswith("task")
        return ParseResult(problem=ParseProblem.BAD_TASK_LIST) if digits else message
    tasks: set[int] = set()
    for part in listed[1].strip().split(","):
        found = _RANGE.fullmatch(part.strip())
        low, high = (int(found[1]), int(found[2] or found[1])) if found else (0, 0)
        if not 1 <= low <= high:
            return ParseResult(problem=ParseProblem.BAD_TASK_LIST)
        tasks.update(range(low, high + 1))
    return ParseResult(command=Command(verb=verb, tasks=tuple(sorted(tasks))))


def event_for(verb: Verb) -> Event | None:
    """The move a command asks for. Status and free messages do not move anything."""
    return None if verb in {Verb.STATUS, Verb.MESSAGE} else Event(verb.value)


def replies_for(state: State) -> tuple[str, ...]:
    """What a person can usefully write now, shown whenever the factory waits or refuses."""
    match state:
        case EpicState.NEW:
            return ("@ai start",)
        case StoryState.WAITING:
            return ("add the label: ai", "@ai send back <reason>")
        case EpicState.PLAN_TO_APPROVE:
            return ("@ai approve", "@ai changes <what>", "@ai reject")
        case StoryState.TASKS_TO_APPROVE:
            return ("@ai approve", "@ai approve 1-2", "@ai changes <what>",
                    "@ai send back <reason>", "@ai reject")  # fmt: skip
        case EpicState.TO_ACCEPT | StoryState.TO_ACCEPT:
            return ("@ai accept", "@ai changes <what>")
        case EpicState.QUESTION_OPEN | StoryState.QUESTION_OPEN | TaskState.QUESTION_OPEN:
            return ("@ai answer <your answer>",)
        case EpicState.PAUSED | StoryState.PAUSED | TaskState.PAUSED:
            return ("@ai resume", "@ai cancel")
        case EpicState.NEEDS_HELP | StoryState.NEEDS_HELP | TaskState.NEEDS_HELP:
            return ("@ai retry", "@ai cancel")
        case EpicState.EXPIRED | StoryState.EXPIRED | TaskState.EXPIRED:
            return ("@ai restart",)
        case EpicState.REOPENING | StoryState.REOPENING | TaskState.REOPENING:
            return ("@ai answer <your answers>", "@ai confirm", "@ai cancel")
        case EpicState.CANCELLED | StoryState.CANCELLED | TaskState.CANCELLED:
            return ("@ai reopen",)
        case _:
            return ("@ai status", "@ai stop")
