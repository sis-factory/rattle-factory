"""Signing in at Atlassian (OAuth 2.0), and asking Jira as the person who signed in.

Nobody but an administrator may look up someone else's rights in Jira, but everyone may ask about
their own. The sign-in only allows reading.
"""

import asyncio
import time
from collections import defaultdict
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx

from contracts.models import JiraGrant
from contracts.ports import NotLinked, PeopleVault, SignInFailed
from decisions.order import project_of

_SCOPES = "read:jira-work read:jira-user offline_access"


@dataclass(frozen=True)
class AtlassianApp:
    client_id: str
    client_secret: str
    cloud_id: str  # the one Jira site the factory works for
    return_to: str  # the page Atlassian sends people back to
    sign_in_url: str = "https://auth.atlassian.com"  # as seen by a browser
    auth_url: str = "https://auth.atlassian.com"
    api_url: str = "https://api.atlassian.com"


class Atlassian:
    def __init__(self, http: httpx.AsyncClient, app: AtlassianApp) -> None:
        self._http, self._app = http, app

    def address(self, state: str) -> str:
        query = {
            "audience": "api.atlassian.com",
            "client_id": self._app.client_id,
            "scope": _SCOPES,
            "redirect_uri": self._app.return_to,
            "state": state,
            "response_type": "code",
            "prompt": "consent",
        }
        return f"{self._app.sign_in_url}/authorize?{urlencode(query)}"

    async def _token(self, **fields: str) -> dict[str, Any] | None:
        app = {"client_id": self._app.client_id, "client_secret": self._app.client_secret}
        answer = await self._http.post(f"{self._app.auth_url}/oauth/token", json=app | fields)
        if answer.status_code in {400, 403} and answer.json().get("error") == "invalid_grant":
            return None
        answer.raise_for_status()
        return dict(answer.json())

    async def as_person(self, path: str, access: str, **params: str) -> httpx.Response:
        return await self._http.get(
            f"{self._app.api_url}/{path}",
            params=params,
            headers={"Authorization": f"Bearer {access}"},
        )

    @property
    def jira(self) -> str:
        return f"ex/jira/{self._app.cloud_id}/rest/api/3"

    async def finish(self, code: str) -> JiraGrant:
        token = await self._token(
            grant_type="authorization_code", code=code, redirect_uri=self._app.return_to
        )
        if token is None:
            raise SignInFailed("Atlassian didn't accept this sign-in.")
        access = token["access_token"]
        sites = await self.as_person("oauth/token/accessible-resources", access)
        sites.raise_for_status()
        if self._app.cloud_id not in {site["id"] for site in sites.json()}:
            raise SignInFailed("Please choose the Jira site that the factory works for.")
        me = await self.as_person(f"{self.jira}/myself", access)
        me.raise_for_status()
        return JiraGrant(
            account_id=me.json()["accountId"],
            display_name=me.json()["displayName"],
            refresh_token=token["refresh_token"],
        )

    async def refresh(self, refresh_token: str) -> tuple[str, str, float] | None:
        token = await self._token(grant_type="refresh_token", refresh_token=refresh_token)
        if token is None:
            return None
        return token["access_token"], token["refresh_token"], float(token["expires_in"])


class JiraAccess:
    """What a person may do in Jira, in Jira's own words."""

    def __init__(self, atlassian: Atlassian, people: PeopleVault) -> None:
        self._atlassian, self._people = atlassian, people
        self._access: dict[str, tuple[str, float]] = {}  # kept in memory only
        self._one_at_a_time: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def _token_for(self, account_id: str) -> str:
        async with self._one_at_a_time[account_id]:
            token, until = self._access.get(account_id, ("", 0.0))
            if time.monotonic() < until:
                return token
            for _ in range(3):
                held = await self._people.load(account_id)
                if held is None:
                    raise NotLinked
                grant, version = held
                fresh = await self._atlassian.refresh(grant.refresh_token)
                if fresh is None:
                    # Either another process or a new sign-in replaced it, or it was withdrawn.
                    again = await self._people.load(account_id)
                    if again is not None and again[1] != version:
                        continue
                    await self._people.forget(account_id)
                    raise NotLinked
                access, replacement, seconds = fresh
                # Every use replaces the stored sign-in; the old one stops working.
                renewed = grant.model_copy(update={"refresh_token": replacement})
                await self._people.save(renewed, replaces=version)
                self._access[account_id] = (access, time.monotonic() + seconds - 60)
                return access
            raise RuntimeError("the stored sign-in keeps changing")

    async def _may(self, account_id: str, where: dict[str, str], *wanted: str) -> bool:
        for _ in range(2):
            access = await self._token_for(account_id)
            answer = await self._atlassian.as_person(
                f"{self._atlassian.jira}/mypermissions",
                access,
                permissions=",".join(wanted),
                **where,
            )
            if answer.status_code != 401:
                break
            self._access.pop(account_id, None)  # withdrawn early; the next round finds out
        else:
            raise NotLinked
        if answer.status_code == 404:
            return False  # Jira's way of saying that this person can't see it
        answer.raise_for_status()
        held = answer.json()["permissions"]
        return all(held[name]["havePermission"] for name in wanted)

    async def can_view(self, key: str, account_id: str) -> bool:
        return await self._may(account_id, {"issueKey": key}, "BROWSE_PROJECTS")

    async def can_edit(self, key: str, account_id: str) -> bool:
        return await self._may(account_id, {"issueKey": key}, "BROWSE_PROJECTS", "EDIT_ISSUES")

    async def can_create(self, beside: str, account_id: str) -> bool:
        """May this person create tickets in the project of the given one?"""
        project = {"projectKey": project_of(beside)}
        return await self._may(
            account_id, project, "BROWSE_PROJECTS", "CREATE_ISSUES", "LINK_ISSUES"
        )
