"""Start the gateway: the only place where its parts are chosen and connected."""

import asyncio
from functools import partial

import uvicorn
from psycopg_pool import AsyncConnectionPool
from temporalio.client import Client
from temporalio.contrib.pydantic import pydantic_data_converter

from apps.settings import Settings
from gateway.app import Dispatcher, create_app
from gateway.inbox import PostgresInbox
from orchestrator.client import TemporalSignals
from security.signatures import signed_by


async def main() -> None:
    settings = Settings()
    temporal = await Client.connect(
        settings.temporal_address,
        namespace=settings.temporal_namespace,
        data_converter=pydantic_data_converter,
        lazy=True,  # webhooks are accepted and saved even while Temporal is down
    )
    async with AsyncConnectionPool(settings.database_url, open=False) as pool:
        inbox = PostgresInbox(pool)
        await inbox.prepare()
        dispatcher = Dispatcher(
            inbox, TemporalSignals(temporal), settings.projects, settings.own_account
        )
        app = create_app(
            inbox,
            dispatcher,
            partial(signed_by, settings.jira_webhook_secrets),
            partial(signed_by, settings.github_webhook_secrets),
        )
        # Inside a container the pod's own address is the only one there is.
        config = uvicorn.Config(app, host="0.0.0.0", port=8080, access_log=False)  # noqa: S104
        await uvicorn.Server(config).serve()


if __name__ == "__main__":
    asyncio.run(main())
