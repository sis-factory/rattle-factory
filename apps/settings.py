"""Settings come from the environment and, where there is one, from OpenBao."""

import asyncio
import json
import os
import ssl
from collections.abc import Generator, Mapping
from dataclasses import asdict
from functools import cached_property
from pathlib import Path

import httpx
from pydantic import TypeAdapter

from connectors.atlassian import AtlassianApp
from connectors.claude import MODELS
from connectors.claude_planner import Levels
from contracts.models import Level, Project
from security.openbao import OpenBao, read_settings


class BearerToken(httpx.Auth):
    def __init__(self, token: str) -> None:
        self._token = token

    def auth_flow(self, request: httpx.Request) -> Generator[httpx.Request, httpx.Response]:
        request.headers["authorization"] = f"Bearer {self._token}"
        yield request


class Settings:
    def __init__(self, values: Mapping[str, str] = os.environ) -> None:
        self._values = values

    def _need(self, name: str) -> str:
        value = self._values.get(name, "")
        if not value:
            raise SystemExit(f"missing setting: {name}")
        return value

    @property
    def temporal_address(self) -> str:
        return self._need("TEMPORAL_ADDRESS")

    @property
    def temporal_namespace(self) -> str:
        return self._values.get("TEMPORAL_NAMESPACE", "default")

    @property
    def database_url(self) -> str:
        return self._need("DATABASE_URL")

    @property
    def jira_webhook_secrets(self) -> list[str]:
        return [s for s in self._need("JIRA_WEBHOOK_SECRETS").split(",") if s]

    @property
    def own_account(self) -> str:
        return self._need("JIRA_SERVICE_ACCOUNT_ID")

    @cached_property
    def projects(self) -> dict[str, Project]:
        """A team's rules hold for all its projects; a project's own rules come on top."""
        teams = json.loads(self._values.get("TEAMS") or "{}")
        projects = json.loads(self._need("PROJECTS"))
        if unknown := teams.keys() - {p.get("team") for p in projects.values()}:
            raise SystemExit(f"rules for unknown teams: {', '.join(sorted(unknown))}")
        for one in projects.values():
            one["rules"] = {**(teams.get(one.get("team")) or {}), **(one.get("rules") or {})}
        return TypeAdapter(dict[str, Project]).validate_python(projects)

    @property
    def people_file(self) -> str:
        return self._need("PEOPLE_FILE")

    @property
    def claude_key(self) -> str:
        return self._values.get("ANTHROPIC_API_KEY", "")

    @property
    def levels(self) -> Levels:
        def level(name: str, usual: Level) -> Level:
            value = self._values.get(name) or usual
            if value not in set(Level):
                raise SystemExit(f"{name} must be cheap or high")
            return Level(value)

        return Levels(
            requirements=level("REQUIREMENTS_MODEL", Levels.requirements),
            architect=level("ARCHITECT_MODEL", Levels.architect),
            reopening=level("REOPENING_MODEL", Levels.reopening),
            coder=level("CODER_MODEL", Levels.coder),
        )

    def describe_agents(self) -> str:
        if not self.claude_key:
            return "sample agents, because no Claude key is set"
        return ", ".join(f"{who}: {MODELS[lv]}" for who, lv in asdict(self.levels).items())

    @property
    def link_url(self) -> str:
        return self._need("LINK_URL")

    @property
    def atlassian_app(self) -> AtlassianApp:
        usual = AtlassianApp
        return AtlassianApp(
            client_id=self._need("JIRA_CLIENT_ID"),
            client_secret=self._need("JIRA_CLIENT_SECRET"),
            cloud_id=self._need("JIRA_CLOUD_ID"),
            return_to=self.link_url + "/link/done",
            sign_in_url=self._values.get("ATLASSIAN_SIGN_IN_URL") or usual.sign_in_url,
            auth_url=self._values.get("ATLASSIAN_AUTH_URL") or usual.auth_url,
            api_url=self._values.get("ATLASSIAN_API_URL") or usual.api_url,
        )

    def openbao_http(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=self._need("OPENBAO_ADDR"), timeout=10)

    def openbao(self, http: httpx.AsyncClient) -> OpenBao:
        file = Path(self._need("OPENBAO_TOKEN_FILE"))
        # Kubernetes replaces the token in the file every few minutes, so read it each time.
        return OpenBao(http, self._need("OPENBAO_ROLE"), lambda: file.read_text().strip())

    @property
    def github_webhook_secrets(self) -> list[str]:
        return [s for s in self._need("GITHUB_WEBHOOK_SECRETS").split(",") if s]

    def github_http(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self._need("GITHUB_URL"),
            headers={
                "Authorization": f"Bearer {self._need('GITHUB_TOKEN')}",
                "Accept": "application/vnd.github+json",
            },
            timeout=10,
        )

    @property
    def rules_program(self) -> str:
        return self._need("RULES_PROGRAM")

    @property
    def sandbox_image(self) -> str:
        return self._need("SANDBOX_IMAGE")

    @property
    def sandbox_namespace(self) -> str:
        return self._need("SANDBOX_NAMESPACE")

    @property
    def sandbox_runtime(self) -> str:
        return self._values.get("SANDBOX_RUNTIME", "")

    def kubernetes_http(self) -> httpx.AsyncClient:
        """Kubernetes lets the worker manage sandboxes, and nothing else."""
        folder = Path(self._need("KUBERNETES_FOLDER"))

        async def sign_in(request: httpx.Request) -> None:  # the token is renewed on disk
            token = (folder / "token").read_text().strip()  # noqa: ASYNC240 - a file in memory
            request.headers["authorization"] = f"Bearer {token}"

        return httpx.AsyncClient(
            base_url="https://kubernetes.default.svc",
            verify=ssl.create_default_context(cafile=str(folder / "ca.crt")),
            event_hooks={"request": [sign_in]},
            timeout=20,
        )

    def _jira_login(self) -> httpx.Auth:
        """The token of a service account is enough; a person's needs their address too."""
        token, user = self._need("JIRA_TOKEN"), self._values.get("JIRA_USER", "")
        return httpx.BasicAuth(user, token) if user else BearerToken(token)

    def jira_http(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self._need("JIRA_URL"),
            auth=self._jira_login(),
            timeout=10,
        )


async def load_settings() -> Settings:
    """Where OpenBao holds the settings, they win over the environment."""
    here = Settings()
    if os.environ.get("SETTINGS_IN_OPENBAO") != "true":
        return here
    async with here.openbao_http() as http:
        for left in reversed(range(30)):  # on the very first start it is still being set up
            try:
                return Settings({**os.environ, **await read_settings(here.openbao(http))})
            except (httpx.HTTPStatusError, httpx.TransportError):
                if not left:
                    raise
                await asyncio.sleep(2)
    raise AssertionError("unreachable")
