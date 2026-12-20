"""Have the factory read Jira's last hours. For when Jira couldn't reach a gateway that was itself
running, which the factory can't notice. Use: python -m apps.catch_up <hours>"""

import asyncio
import sys
from datetime import timedelta

from psycopg_pool import AsyncConnectionPool

from apps.settings import Settings
from gateway.inbox import PostgresInbox


async def main(hours: float) -> None:
    if not 0 < hours <= 24 * 30:
        raise SystemExit("give the number of hours, at most 720")
    async with AsyncConnectionPool(Settings().database_url, open=False) as pool:
        await PostgresInbox(pool).missed(timedelta(hours=hours))
    print("The factory will read Jira now. Commands it has already handled are skipped.")


if __name__ == "__main__":
    asyncio.run(main(float(sys.argv[1])))
