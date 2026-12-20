"""After an outage, read Jira once for what was missed. Runs in the worker: the gateway, which the
internet can reach, has no access to Jira."""

import asyncio
import json
import logging
from collections.abc import Collection, Mapping
from datetime import timedelta

from contracts.models import Project
from contracts.ports import History, Inbox, SignalSender

log = logging.getLogger("catch-up")
OVERLAP = timedelta(minutes=2)  # what is read twice is recognised and handled once


async def catch_up(inbox: Inbox, history: History, projects: Collection[str]) -> int:
    """Puts missed events in the inbox, as if their webhooks had arrived."""
    new = 0
    for outage in await inbox.outages():
        for missed in await history.since(projects, outage.since - OVERLAP):
            body = json.dumps(missed.payload).encode()
            new += await inbox.put(f"catch-up:{missed.id}", body, missed.happened_at)
        await inbox.caught_up(outage.id)
        log.info("caught up with Jira since %s: %s events read", outage.since, new)
    return new


async def keep_up(
    inbox: Inbox,
    history: History,
    sender: SignalSender,
    projects: Mapping[str, Project],
    every: float = 5,
    retry: float = 30,
) -> None:
    """Looks in our own database for outages. Jira is read only when there was one."""
    while True:
        try:
            if await inbox.outages():
                await catch_up(inbox, history, projects)
                for repo in sorted({p.repo for p in projects.values()}):
                    await sender.recheck(repo)
        except Exception:
            log.exception("could not catch up with Jira, will retry")
            await asyncio.sleep(retry)
        await asyncio.sleep(every)
