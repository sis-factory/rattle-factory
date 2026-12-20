"""Reads what happened in Jira since a moment, in the same form as Jira's webhooks."""

import math
from collections.abc import AsyncIterator, Iterable
from datetime import UTC, datetime
from typing import Any

import httpx

from contracts.models import Missed

_PAGE = 100
_FIELDS = {"labels", "status", "Link"}


class JiraHistory:
    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http

    async def _get(self, path: str, **params: Any) -> Any:
        answer = await self._http.get(f"/rest/api/3/{path}", params=params)
        answer.raise_for_status()
        return answer.json()

    async def since(self, projects: Iterable[str], moment: datetime) -> list[Missed]:
        """Comments, and changes of label, status or link, oldest first."""
        found: list[Missed] = []
        async for issue in self._changed(projects, moment):
            try:
                found += [m async for m in self._comments(issue, moment)]
                found += [m async for m in self._changes(issue, moment)]
            except httpx.HTTPStatusError as error:
                if error.response.status_code != 404:  # deleted, or hidden, in the meantime
                    raise
        return sorted(found, key=lambda m: m.happened_at)

    async def _changed(
        self, projects: Iterable[str], moment: datetime
    ) -> AsyncIterator[dict[str, Any]]:
        # Minutes before now, because a date would be read in the time zone of the account.
        minutes = math.ceil((datetime.now(UTC) - moment).total_seconds() / 60) + 1
        names = ", ".join(f'"{p}"' for p in sorted(projects))
        jql = f'project in ({names}) AND updated >= "-{minutes}m" ORDER BY updated ASC'
        more: dict[str, str] = {}
        while True:
            page = await self._get(
                "search/jql",
                jql=jql,
                fields="issuetype,parent,labels,status",
                maxResults=_PAGE,
                **more,
            )
            for issue in page["issues"]:
                yield {"key": issue["key"], "fields": issue["fields"]}
            if not page.get("nextPageToken"):
                return
            more = {"nextPageToken": page["nextPageToken"]}

    async def _comments(self, issue: dict[str, Any], moment: datetime) -> AsyncIterator[Missed]:
        start = 0
        while True:
            page = await self._get(
                f"issue/{issue['key']}/comment",
                orderBy="-created",
                startAt=start,
                maxResults=_PAGE,
            )
            for comment in page["comments"]:
                created = datetime.fromisoformat(comment["created"])
                if created < moment:
                    return
                yield Missed(
                    id=f"comment:{comment['id']}",
                    happened_at=created,
                    payload={
                        "webhookEvent": "comment_created",
                        "comment": comment,
                        "issue": issue,
                    },
                )
            start += len(page["comments"])
            if not page["comments"] or start >= page["total"]:
                return

    async def _changes(self, issue: dict[str, Any], moment: datetime) -> AsyncIterator[Missed]:
        start = 0
        while True:
            page = await self._get(
                f"issue/{issue['key']}/changelog", startAt=start, maxResults=_PAGE
            )
            for change in page["values"]:
                created = datetime.fromisoformat(change["created"])
                items = [i for i in change["items"] if i.get("field") in _FIELDS]
                if created >= moment and items:
                    yield Missed(
                        id=f"change:{change['id']}",
                        happened_at=created,
                        payload={
                            "webhookEvent": "jira:issue_updated",
                            "user": change.get("author"),
                            "changelog": {"id": change["id"], "items": items},
                            "issue": issue,
                        },
                    )
            start += len(page["values"])
            if not page["values"] or start >= page["total"]:
                return
