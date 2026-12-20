"""Imitates the parts of GitHub that the factory uses, including refusing a merge that the rules
don't allow. Every repository starts with the files of the demo shop, and appears when first asked
for. Reviews, conflicts and checks other than the factory's are not imitated."""

import asyncio
import base64
import hashlib
import json
import os
import uuid
from datetime import UTC, datetime
from fnmatch import fnmatch
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Request

from security.signatures import sign

Files = dict[str, str]
_SHOP = Path(__file__).parent / "demo_shop"


def _demo_files() -> Files:
    paths = (p for p in _SHOP.rglob("*") if p.is_file() and "cache" not in str(p))
    return {str(p.relative_to(_SHOP)): p.read_text() for p in paths}


def _blob(text: str) -> str:
    return hashlib.sha1(text.encode(), usedforsecurity=False).hexdigest()


def _sha() -> str:
    return (uuid.uuid4().hex * 2)[:40]


class FakeGitHub:
    def __init__(self, hook: httpx.AsyncClient, secret: str) -> None:
        self.hook, self.secret = hook, secret
        self.repos: dict[str, dict[str, Any]] = {}
        self._sending: set[asyncio.Task[None]] = set()
        self.app = self._routes()

    def repo(self, name: str) -> dict[str, Any]:
        if name in self.repos:
            return self.repos[name]
        first = _sha()
        self.repos[name] = {
            "branches": {"main": first},
            "commits": {first: (_demo_files(), None)},  # the files, and the commit before
            "trees": {},
            "pulls": [],
            "statuses": {},
            "rulesets": [],
        }
        return self.repos[name]

    def files(self, name: str, commit: str) -> Files:
        return dict(self.repo(name)["commits"].get(commit, ({}, None))[0])

    def _add(self, name: str, files: Files, parent: str | None) -> str:
        commit = _sha()
        self.repo(name)["commits"][commit] = (files, parent)
        return commit

    def _merged_files(self, name: str, head: str, base: str) -> Files:
        """What the head changed since it left the base, on top of what the base has now."""
        commits, before = self.repo(name)["commits"], set()
        at: str | None = base
        while at in commits:
            before.add(at)
            at = commits[at][1]
        at = head
        while at in commits and at not in before:
            at = commits[at][1]
        old, new = self.files(name, at or ""), self.files(name, head)
        after = self.files(name, base) | {p: t for p, t in new.items() if old.get(p) != t}
        return {p: t for p, t in after.items() if p in new or p not in old}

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

    def pull(
        self, name: str, head: str, base: str, title: str = "", body: str = ""
    ) -> dict[str, Any]:
        repo = self.repo(name)
        branches = repo["branches"]
        if head not in branches or base not in branches:
            raise HTTPException(422, "no such branch")
        if branches[head] == branches[base]:  # as if there were commits on it
            branches[head] = self._add(name, self.files(name, branches[head]), branches[head])
        number = len(repo["pulls"]) + 1
        pull = {
            "number": number,
            "html_url": f"https://github.example/{name}/pull/{number}",
            "title": title,
            "body": body,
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
        branches, base = self.repo(name)["branches"], pull["base"]["ref"]
        files = self._merged_files(name, pull["head"]["sha"], branches[base])
        branches[base] = self._add(name, files, branches[base])
        self._emit(name, "closed", pull)

    def close(self, name: str, number: int) -> None:
        pull = self._pull(name, number)
        pull["state"] = "closed"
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

        @app.get(root + "/git/commits/{sha}")
        async def commit(owner: str, name: str, sha: str) -> dict[str, Any]:
            if sha not in self.repo(f"{owner}/{name}")["commits"]:
                raise HTTPException(404, "Not Found")
            return {"sha": sha, "tree": {"sha": sha}}  # a commit's number also names its files

        @app.get(root + "/git/trees/{sha}")
        async def tree(owner: str, name: str, sha: str) -> dict[str, Any]:
            files = self.files(f"{owner}/{name}", sha)
            entries = [
                {"path": p, "mode": "100644", "type": "blob", "sha": _blob(t), "size": len(t)}
                for p, t in files.items()
            ]
            return {"sha": sha, "tree": entries, "truncated": False}

        @app.get(root + "/git/blobs/{sha}")
        async def blob(owner: str, name: str, sha: str) -> dict[str, str]:
            for files, _ in self.repo(f"{owner}/{name}")["commits"].values():
                for text in files.values():
                    if _blob(text) == sha:
                        content = base64.b64encode(text.encode()).decode()
                        return {"sha": sha, "encoding": "base64", "content": content}
            raise HTTPException(404, "Not Found")

        @app.post(root + "/git/trees", status_code=201)
        async def add_tree(owner: str, name: str, request: Request) -> dict[str, str]:
            body = await request.json()
            files = self.files(f"{owner}/{name}", body["base_tree"])
            for one in body["tree"]:
                if "content" in one:
                    files[one["path"]] = one["content"]
                else:
                    del files[one["path"]]
            new = _sha()
            self.repo(f"{owner}/{name}")["trees"][new] = files
            return {"sha": new}

        @app.post(root + "/git/commits", status_code=201)
        async def add_commit(owner: str, name: str, request: Request) -> dict[str, str]:
            body = await request.json()
            files = self.repo(f"{owner}/{name}")["trees"][body["tree"]]
            return {"sha": self._add(f"{owner}/{name}", files, body["parents"][0])}

        @app.get(root + "/pulls")
        async def pulls(
            owner: str, name: str, state: str = "open", head: str = "", page: int = 1
        ) -> list[dict[str, Any]]:
            found = [p for p in self.repo(f"{owner}/{name}")["pulls"]]
            found = [p for p in found if state in (p["state"], "all")]
            if head:
                found = [p for p in found if f"{owner}:{p['head']['ref']}" == head]
            found = sorted(found, key=lambda p: -int(p["number"])) if state != "open" else found
            return found[(page - 1) * 100 : page * 100]

        @app.post(root + "/pulls", status_code=201)
        async def open_pull(owner: str, name: str, request: Request) -> dict[str, Any]:
            body = await request.json()
            more = (body.get("title", ""), body.get("body", ""))
            return self.pull(f"{owner}/{name}", body["head"], body["base"], *more)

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
