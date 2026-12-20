"""GitHub through its REST API. Nothing outside this file knows GitHub's field names."""

from typing import Any

import httpx

from contracts.models import PullRequest
from decisions.order import CHECK

_RULES = "software-factory"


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

    async def open_pulls(self, repo: str) -> list[PullRequest]:
        pulls: list[PullRequest] = []
        page = 1
        while True:
            params = {"state": "open", "per_page": 100, "page": page}
            found = await self._call("GET", f"/repos/{repo}/pulls", params=params)
            for pull in found:
                head = pull["head"]
                own = (head.get("repo") or {}).get("full_name") == repo
                pulls.append(
                    PullRequest(
                        number=pull["number"],
                        # A branch of the same name in someone's fork isn't the factory's.
                        head=head["ref"] if own else f"fork:{head['ref']}",
                        base=pull["base"]["ref"],
                        sha=head["sha"],
                    )
                )
            if len(found) < 100:
                return pulls
            page += 1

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
            # Story branches are left out: the coding agent works directly on them.
            "conditions": {
                "ref_name": {
                    "include": ["~DEFAULT_BRANCH", "refs/heads/feature/*"],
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
