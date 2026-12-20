"""OpenBao, reached with the pod's own short-lived Kubernetes token, so no password for it exists
anywhere."""

import hashlib
from collections.abc import Callable
from typing import Any

import httpx

from contracts.models import JiraGrant


class OpenBao:
    def __init__(self, http: httpx.AsyncClient, role: str, pod_token: Callable[[], str]) -> None:
        self._http, self._role, self._pod_token = http, role, pod_token
        self._token = ""

    async def _login(self) -> None:
        answer = await self._http.post(
            "/v1/auth/kubernetes/login", json={"role": self._role, "jwt": self._pod_token()}
        )
        answer.raise_for_status()
        self._token = str(answer.json()["auth"]["client_token"])

    async def call(self, method: str, path: str, body: Any = None) -> httpx.Response:
        for _ in range(2):
            if not self._token:
                await self._login()
            answer = await self._http.request(
                method, f"/v1/secret/{path}", json=body, headers={"X-Vault-Token": self._token}
            )
            if answer.status_code != 403:
                break
            self._token = ""  # it lives for minutes only; get a new one, once
        return answer


async def read_settings(bao: OpenBao) -> dict[str, str]:
    answer = await bao.call("GET", "data/factory")
    if answer.status_code == 404:
        return {}  # nothing has been set yet
    answer.raise_for_status()
    return {str(k): str(v) for k, v in answer.json()["data"]["data"].items()}


class OpenBaoPeople:
    """People's Jira sign-ins, one entry each."""

    def __init__(self, bao: OpenBao) -> None:
        self._bao = bao

    @staticmethod
    def _name(account_id: str) -> str:
        return "people/" + hashlib.sha256(account_id.encode()).hexdigest()

    async def load(self, account_id: str) -> tuple[JiraGrant, int] | None:
        answer = await self._bao.call("GET", f"data/{self._name(account_id)}")
        if answer.status_code == 404:
            return None
        answer.raise_for_status()
        held = answer.json()["data"]
        return JiraGrant.model_validate(held["data"]), int(held["metadata"]["version"])

    async def save(self, grant: JiraGrant, replaces: int | None = None) -> bool:
        body: dict[str, Any] = {"data": grant.model_dump()}
        if replaces is not None:
            body["options"] = {"cas": replaces}
        answer = await self._bao.call("POST", f"data/{self._name(grant.account_id)}", body)
        if answer.status_code == 400 and "check-and-set" in answer.text:
            return False
        answer.raise_for_status()
        return True

    async def forget(self, account_id: str) -> None:
        answer = await self._bao.call("DELETE", f"metadata/{self._name(account_id)}")
        answer.raise_for_status()


class MemoryPeople:
    """For tests."""

    def __init__(self) -> None:
        self.held: dict[str, tuple[JiraGrant, int]] = {}

    async def load(self, account_id: str) -> tuple[JiraGrant, int] | None:
        return self.held.get(account_id)

    async def save(self, grant: JiraGrant, replaces: int | None = None) -> bool:
        version = self.held[grant.account_id][1] if grant.account_id in self.held else 0
        if replaces is not None and replaces != version:
            return False
        self.held[grant.account_id] = (grant, version + 1)
        return True

    async def forget(self, account_id: str) -> None:
        self.held.pop(account_id, None)
