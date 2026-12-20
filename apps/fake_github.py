"""Imitates the parts of GitHub that the factory uses, including refusing a merge that the rules
don't allow. Repositories appear when first asked for. Reviews are not imitated."""

import asyncio
import json
import os
import uuid
from datetime import UTC, datetime
from fnmatch import fnmatch
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Request

from security.signatures import sign


def _sha() -> str:
    return (uuid.uuid4().hex * 2)[:40]


class FakeGitHub:
    def __init__(self, hook: httpx.AsyncClient, secret: str) -> None:
        self.hook, self.secret = hook, secret
        self.repos: dict[str, dict[str, Any]] = {}
        self._sending: set[asyncio.Task[None]] = set()
        self.app = self._routes()

    def repo(self, name: str) -> dict[str, Any]:
        new: dict[str, Any] = {
            "branches": {"main": _sha()},
            "pulls": [],
            "statuses": {},
            "rulesets": [],
        }
        return self.repos.setdefault(name, new)

    def checks(self, name: str, pull: dict[str, Any]) -> dict[str, str]:
        """The newest state of each check."""
        every = self.repo(name)["statuses"].get(pull["head"]["sha"], [])
        return {s["context"]: s["state"] for s in every}

    def _emit(self, name: str, action: str, pull: dict[str, Any]) -> None:
        body = {"action": action, "pull_request": pull, "repository": {"full_name": name}}
        task = asyncio.create_task(self._send(json.dumps(body).encode()))
        self._sending.add(task)
        task.add_done_callback(self._sending.discard)

    async def _send(self, body: bytes) -> None:
        headers = {
            "content-type": "application/json",
            "x-hub-signature-256": sign(self.secret, body),
            "x-github-delivery": str(uuid.uuid4()),
        }
        try:  # GitHub doesn't repeat a webhook that failed
            await self.hook.post("/webhooks/github", content=body, headers=headers)
        except httpx.TransportError:
            pass

    def pull(self, name: str, head: str, base: str) -> dict[str, Any]:
        repo = self.repo(name)
        if head not in repo["branches"] or base not in repo["branches"]:
            raise HTTPException(422, "no such branch")
        repo["branches"][head] = _sha()  # as if there were commits on it
        pull = {
            "number": len(repo["pulls"]) + 1,
            "state": "open",
            "merged_at": None,
            "head": {"ref": head, "sha": repo["branches"][head], "repo": {"full_name": name}},
            "base": {"ref": base},
        }
        repo["pulls"].append(pull)
        self._emit(name, "opened", pull)
        return pull

    def _required(self, name: str, branch: str) -> set[str]:
        needed = set()
        for ruleset in self.repo(name)["rulesets"]:
            patterns = ruleset["conditions"]["ref_name"]["include"]
            ref = f"refs/heads/{branch}"
            main = branch == "main" and "~DEFAULT_BRANCH" in patterns
            if main or any(fnmatch(ref, p) for p in patterns):
                for rule in ruleset["rules"]:
                    if rule["type"] == "required_status_checks":
                        checks = rule["parameters"]["required_status_checks"]
                        needed |= {c["context"] for c in checks}
        return needed

    def merge(self, name: str, number: int) -> None:
        pull = self._pull(name, number)
        states = self.checks(name, pull)
        missing = [
            c for c in self._required(name, pull["base"]["ref"]) if states.get(c) != "success"
        ]
        if pull["state"] != "open" or missing:
            raise HTTPException(405, f"Required status check is expected: {missing}")
        pull |= {"state": "closed", "merged_at": datetime.now(UTC).isoformat()}
        self.repo(name)["branches"][pull["base"]["ref"]] = _sha()
        self._emit(name, "closed", pull)

    def _pull(self, name: str, number: int) -> dict[str, Any]:
        pulls: list[dict[str, Any]] = self.repo(name)["pulls"]
        if not 1 <= number <= len(pulls):
            raise HTTPException(404, "no such pull request")
        return pulls[number - 1]

    def _routes(self) -> FastAPI:
        app = FastAPI(title="Fake GitHub", docs_url=None)
        root = "/repos/{owner}/{name}"

        @app.get("/healthz")
        async def healthz() -> dict[str, str]:
            return {"status": "ok"}

        @app.get(root)
        async def about(owner: str, name: str) -> dict[str, str]:
            self.repo(f"{owner}/{name}")
            return {"full_name": f"{owner}/{name}", "default_branch": "main"}

        @app.get(root + "/git/ref/heads/{branch:path}")
        async def ref(owner: str, name: str, branch: str) -> dict[str, Any]:
            branches = self.repo(f"{owner}/{name}")["branches"]
            if branch not in branches:
                raise HTTPException(404, "Not Found")
            return {"ref": f"refs/heads/{branch}", "object": {"sha": branches[branch]}}

        @app.post(root + "/git/refs", status_code=201)
        async def create_ref(owner: str, name: str, request: Request) -> None:
            body = await request.json()
            branches = self.repo(f"{owner}/{name}")["branches"]
            branch = body["ref"].removeprefix("refs/heads/")
            if branch in branches:
                raise HTTPException(422, "Reference already exists")
            branches[branch] = body["sha"]

        @app.get(root + "/pulls")
        async def pulls(
            owner: str, name: str, state: str = "open", head: str = "", page: int = 1
        ) -> list[dict[str, Any]]:
            found = [p for p in self.repo(f"{owner}/{name}")["pulls"] if p["state"] == state]
            if head:
                found = [p for p in found if f"{owner}:{p['head']['ref']}" == head]
            return found[(page - 1) * 100 : page * 100]

        @app.post(root + "/pulls", status_code=201)
        async def open_pull(owner: str, name: str, request: Request) -> dict[str, Any]:
            body = await request.json()
            return self.pull(f"{owner}/{name}", body["head"], body["base"])

        @app.put(root + "/pulls/{number}/merge")
        async def merge(owner: str, name: str, number: int) -> dict[str, bool]:
            self.merge(f"{owner}/{name}", number)
            return {"merged": True}

        @app.get(root + "/commits/{sha}/statuses")
        async def statuses(owner: str, name: str, sha: str) -> list[dict[str, Any]]:
            return list(reversed(self.repo(f"{owner}/{name}")["statuses"].get(sha, [])))

        @app.post(root + "/statuses/{sha}", status_code=201)
        async def set_status(owner: str, name: str, sha: str, request: Request) -> None:
            body = await request.json()
            self.repo(f"{owner}/{name}")["statuses"].setdefault(sha, []).append(body)

        @app.get(root + "/rulesets")
        async def rulesets(owner: str, name: str) -> list[dict[str, Any]]:
            every = self.repo(f"{owner}/{name}")["rulesets"]
            return [{"id": r["id"], "name": r["name"]} for r in every]

        @app.post(root + "/rulesets", status_code=201)
        async def add_rules(owner: str, name: str, request: Request) -> None:
            every = self.repo(f"{owner}/{name}")["rulesets"]
            every.append(await request.json() | {"id": len(every) + 1})

        @app.put(root + "/rulesets/{number}")
        async def change_rules(owner: str, name: str, number: int, request: Request) -> None:
            every = self.repo(f"{owner}/{name}")["rulesets"]
            every[number - 1] = await request.json() | {"id": number}

        return app


def create() -> FastAPI:
    hook = httpx.AsyncClient(base_url=os.environ["GATEWAY_URL"], timeout=10)
    return FakeGitHub(hook, os.environ["GITHUB_WEBHOOK_SECRETS"].split(",")[0]).app
