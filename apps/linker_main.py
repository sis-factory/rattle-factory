"""Start the page where people link their Jira account."""

import asyncio
import logging

import httpx
import uvicorn

from apps.settings import Settings
from connectors.atlassian import Atlassian
from security.linking import create_linker
from security.openbao import OpenBaoPeople


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = Settings()
    async with settings.openbao_http() as bao_http, httpx.AsyncClient(timeout=10) as http:
        app = create_linker(
            Atlassian(http, settings.atlassian_app),
            OpenBaoPeople(settings.openbao(bao_http)),
            secure=settings.link_url.startswith("https://"),
        )
        # No access log: the addresses contain one-time sign-in codes.
        config = uvicorn.Config(app, host="0.0.0.0", port=8080, access_log=False)  # noqa: S104
        await uvicorn.Server(config).serve()


if __name__ == "__main__":
    asyncio.run(main())
