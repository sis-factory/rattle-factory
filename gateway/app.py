"""The only door into the factory: check the signature, save the event, answer at once."""

import asyncio
import contextlib
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping

from fastapi import FastAPI, HTTPException, Request
from pydantic import ValidationError

from contracts.models import Project
from contracts.ports import Inbox, SignalSender
from gateway.github_events import repo_to_check
from gateway.jira_events import Ignored, translate

log = logging.getLogger("gateway")
MAX_BODY = 5 * 1024 * 1024
_GITHUB = "github:"  # marks these deliveries in the inbox


class Dispatcher:
    """Moves saved events to the workflow in order. Retries until the workflow accepts them."""

    def __init__(
        self,
        inbox: Inbox,
        sender: SignalSender,
        projects: Mapping[str, Project],
        own_account: str,
        retry_seconds: float = 2.0,
    ) -> None:
        self._inbox, self._sender = inbox, sender
        self._projects, self._own_account = projects, own_account
        self._retry_seconds = retry_seconds
        self.wake = asyncio.Event()

    async def drain(self) -> None:
        while rows := await self._inbox.pending(50):
            for delivery_id, body in rows:
                try:
                    payload = json.loads(body)
                    send: Awaitable[None]
                    if delivery_id.startswith(_GITHUB):
                        repos = [p.repo for p in self._projects.values()]
                        send = self._sender.recheck(repo_to_check(payload, repos))
                    else:
                        send = self._sender.send(
                            translate(delivery_id, payload, self._projects, self._own_account)
                        )
                except Ignored as why:
                    await self._inbox.reject(delivery_id, str(why))
                except (ValidationError, AttributeError, TypeError, ValueError) as bad:
                    # A payload we can't read must not block the ones behind it.
                    log.error("unreadable webhook %s: %s", delivery_id, type(bad).__name__)
                    await self._inbox.reject(delivery_id, f"unreadable: {type(bad).__name__}")
                else:
                    await send
                    await self._inbox.done(delivery_id)

    async def recheck_all(self) -> None:
        """GitHub never repeats a webhook, so after every start look at all pull requests once."""
        for repo in sorted({p.repo for p in self._projects.values()}):
            await self._sender.recheck(repo)

    async def run(self) -> None:
        looked = False
        while True:
            self.wake.clear()
            try:
                await self._inbox.beat()
                while await self._inbox.must_wait():  # noqa: ASYNC110 - another program ends it
                    await asyncio.sleep(0.5)
                    await self._inbox.beat()
                if not looked:
                    await self.recheck_all()
                    looked = True
                await self.drain()
            except Exception:
                log.exception("could not hand events to the workflow, will retry")
                await asyncio.sleep(self._retry_seconds)
                continue
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.wake.wait(), timeout=20)


def create_app(
    inbox: Inbox,
    dispatcher: Dispatcher,
    from_jira: Callable[[bytes, str | None], bool],
    from_github: Callable[[bytes, str | None], bool],
) -> FastAPI:
    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        running = asyncio.create_task(dispatcher.run())
        yield
        running.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await running

    app = FastAPI(title="Software factory gateway", lifespan=lifespan, docs_url=None)

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    async def save(signed: bool, raw: bytes, delivery_id: str) -> dict[str, bool]:
        if not signed:
            raise HTTPException(401, "bad signature")
        if not 1 <= len(delivery_id.removeprefix(_GITHUB)) <= 200:
            raise HTTPException(400, "missing webhook identifier")
        try:
            new = await inbox.put(delivery_id, raw)
        except Exception as error:
            log.exception("could not save a webhook")
            raise HTTPException(503, "try again") from error  # Jira retries on 503
        dispatcher.wake.set()
        return {"new": new}

    async def read(request: Request) -> bytes:
        body = bytearray()
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_BODY:
                raise HTTPException(413, "too large")
        return bytes(body)

    @app.post("/webhooks/jira", status_code=202)
    async def jira(request: Request) -> dict[str, bool]:
        raw, sent = await read(request), request.headers
        signed = from_jira(raw, sent.get("x-hub-signature"))
        name = sent.get("x-atlassian-webhook-identifier", "").removeprefix(_GITHUB)
        return await save(signed, raw, name)

    @app.post("/webhooks/github", status_code=202)
    async def github(request: Request) -> dict[str, bool]:
        raw, sent = await read(request), request.headers
        signed = from_github(raw, sent.get("x-hub-signature-256"))
        return await save(signed, raw, _GITHUB + sent.get("x-github-delivery", ""))

    return app
