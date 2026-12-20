"""GitHub through its REST API. Nothing outside this file knows GitHub's field names."""

import base64
import contextlib
from typing import Any

import httpx

from contracts.models import CodeChange, PullRequest
from contracts.ports import AgentFailed
from decisions.order import CHECK

_RULES = "software-factory"
MOST_FILES, MOST_BYTES = 300, 300_000  # of a repository that the coding agent can work on
_TOO_LARGE = "This repository is too large for the coding step as it is now."


class GitHub:
    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http

    async def _call(self, method: str, path: str, **kwargs: Any) -> Any:
        answer = await self._http.request(method, path, **kwargs)
        answer.raise_for_status()
        return answer.json() if answer.content else None

    async def _commit(self, repo: str, branch: str) -> str | None:
        answer = await self._http.get(f"/repos/{repo}/git/ref/heads/{branch}")
        if answer.status_code == 404:
            return None
        answer.raise_for_status()
        return str(answer.json()["object"]["sha"])

    async def main_branch(self, repo: str) -> str:
        return str((await self._call("GET", f"/repos/{repo}"))["default_branch"])

    async def has_branch(self, repo: str, branch: str) -> bool:
        return await self._commit(repo, branch) is not None

    async def ensure_branch(self, repo: str, branch: str, base: str) -> None:
        if await self.has_branch(repo, branch):
            return
        start = await self._commit(repo, base)
        if start is None:
            raise RuntimeError(f"{repo} has no branch {base}")
        new = {"ref": f"refs/heads/{branch}", "sha": start}
        answer = await self._http.post(f"/repos/{repo}/git/refs", json=new)
        if answer.status_code == 422 and await self.has_branch(repo, branch):
            return  # someone else was a moment faster
        answer.raise_for_status()

    async def was_merged(self, repo: str, branch: str) -> bool:
        head = f"{repo.split('/')[0]}:{branch}"
        params = {"state": "closed", "head": head, "per_page": 100}
        found = await self._call("GET", f"/repos/{repo}/pulls", params=params)
        return any(pull["merged_at"] for pull in found)

    @staticmethod
    def _pull(repo: str, pull: dict[str, Any]) -> PullRequest:
        head = pull["head"]
        own = (head.get("repo") or {}).get("full_name") == repo
        return PullRequest(
            number=pull["number"],
            # A branch of the same name in someone's fork isn't the factory's.
            head=head["ref"] if own else f"fork:{head['ref']}",
            base=pull["base"]["ref"],
            sha=head["sha"],
            url=pull.get("html_url") or "",
            merged=bool(pull.get("merged_at")),
        )

    async def open_pulls(self, repo: str) -> list[PullRequest]:
        pulls: list[PullRequest] = []
        page = 1
        while True:
            params = {"state": "open", "per_page": 100, "page": page}
            found = await self._call("GET", f"/repos/{repo}/pulls", params=params)
            pulls += [self._pull(repo, pull) for pull in found]
            if len(found) < 100:
                return pulls
            page += 1

    async def closed_pulls(self, repo: str) -> list[PullRequest]:
        params = {"state": "closed", "sort": "updated", "direction": "desc", "per_page": 100}
        found = await self._call("GET", f"/repos/{repo}/pulls", params=params)
        return [self._pull(repo, pull) for pull in found]

    async def find_pull(self, repo: str, branch: str) -> PullRequest | None:
        params = {"state": "all", "head": f"{repo.split('/')[0]}:{branch}"}
        found = await self._call("GET", f"/repos/{repo}/pulls", params=params)
        return self._pull(repo, found[0]) if found else None

    async def open_pull(
        self, repo: str, branch: str, base: str, title: str, text: str
    ) -> PullRequest:
        new = {"head": branch, "base": base, "title": title, "body": text}
        return self._pull(repo, await self._call("POST", f"/repos/{repo}/pulls", json=new))

    async def tip(self, repo: str, branch: str) -> str:
        found = await self._commit(repo, branch)
        if found is None:
            raise RuntimeError(f"{repo} has no branch {branch}")
        return found

    async def _tree(self, repo: str, commit: str) -> tuple[str, list[dict[str, Any]]]:
        tree = (await self._call("GET", f"/repos/{repo}/git/commits/{commit}"))["tree"]["sha"]
        path = f"/repos/{repo}/git/trees/{tree}"
        found = await self._call("GET", path, params={"recursive": "1"})
        if found["truncated"]:
            raise AgentFailed(_TOO_LARGE)
        return str(tree), [one for one in found["tree"] if one["type"] == "blob"]

    async def files(self, repo: str, commit: str) -> dict[str, str]:
        """Every text file. Links and files that aren't text are left out."""
        _, entries = await self._tree(repo, commit)
        entries = [one for one in entries if one["mode"] in {"100644", "100755"}]
        if len(entries) > MOST_FILES or sum(e.get("size", 0) for e in entries) > MOST_BYTES:
            raise AgentFailed(_TOO_LARGE)
        files = {}
        for one in entries:
            blob = await self._call("GET", f"/repos/{repo}/git/blobs/{one['sha']}")
            with contextlib.suppress(UnicodeDecodeError):
                files[one["path"]] = base64.b64decode(blob["content"]).decode()
        return files

    async def commit(self, repo: str, parent: str, change: CodeChange, message: str) -> str:
        """Saves a commit that no branch points to yet."""
        tree, entries = await self._tree(repo, parent)
        modes = {one["path"]: one["mode"] for one in entries}
        new = [
            {"path": f.path, "mode": modes.get(f.path, "100644"), "type": "blob"}
            | ({"sha": None} if f.content is None else {"content": f.content})
            for f in change.files
        ]
        body = {"base_tree": tree, "tree": new}
        made = await self._call("POST", f"/repos/{repo}/git/trees", json=body)
        body = {"message": message, "tree": made["sha"], "parents": [parent]}
        return str((await self._call("POST", f"/repos/{repo}/git/commits", json=body))["sha"])

    async def new_branch(self, repo: str, branch: str, commit: str) -> None:
        new = {"ref": f"refs/heads/{branch}", "sha": commit}
        await self._call("POST", f"/repos/{repo}/git/refs", json=new)

    async def set_check(self, repo: str, sha: str, ok: bool, why: str) -> None:
        new = {"state": "success" if ok else "failure", "description": why[:140]}
        # Newest first. Writing the same again would only use up GitHub's limit for a commit.
        old = await self._call(
            "GET", f"/repos/{repo}/commits/{sha}/statuses", params={"per_page": 100}
        )
        now = next((s for s in old if s["context"] == CHECK), None)
        if now is None or {k: now[k] for k in new} != new:
            await self._call("POST", f"/repos/{repo}/statuses/{sha}", json=new | {"context": CHECK})

    async def protect(self, repo: str) -> None:
        """Work reaches these branches only through a pull request that passed the order check."""
        rules = {
            "name": _RULES,
            "target": "branch",
            "enforcement": "active",
            # Admins of the repository (role 5) can still merge, which GitHub shows and records.
            "bypass_actors": [
                {"actor_id": 5, "actor_type": "RepositoryRole", "bypass_mode": "pull_request"}
            ],
            "conditions": {
                "ref_name": {
                    "include": ["~DEFAULT_BRANCH", "refs/heads/feature/*", "refs/heads/story/*"],
                    "exclude": [],
                }
            },
            "rules": [
                {"type": "non_fast_forward"},
                {
                    "type": "pull_request",
                    "parameters": {
                        "required_approving_review_count": 1,
                        "dismiss_stale_reviews_on_push": True,
                        "require_code_owner_review": False,
                        "require_last_push_approval": False,
                        "required_review_thread_resolution": False,
                    },
                },
                {
                    "type": "required_status_checks",
                    "parameters": {
                        "strict_required_status_checks_policy": True,
                        "do_not_enforce_on_create": True,
                        "required_status_checks": [{"context": CHECK}],
                    },
                },
            ],
        }
        path = f"/repos/{repo}/rulesets"
        for old in await self._call("GET", path, params={"per_page": 100}):
            if old["name"] == _RULES:
                await self._call("PUT", f"{path}/{old['id']}", json=rules)
                return
        await self._call("POST", path, json=rules)
