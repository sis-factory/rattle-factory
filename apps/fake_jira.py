"""A small imitation of Jira Cloud for local use: the few REST calls we make, and signed
webhooks with the same headers, retries and loop behaviour. Never deploy it with real data."""

import asyncio
import html
import itertools
import json
import os
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from security.signatures import sign

OWN = "factory-service-account"
CLOUD_ID = "fake-cloud"
PEOPLE = ("ann", "olu")
STATUSES = {"1": ("To Do", "new"), "3": ("In Progress", "indeterminate"), "5": ("Done", "done")}


class FakeJira:
    def __init__(self, hook: httpx.AsyncClient, secret: str, retry_seconds: float = 1.0) -> None:
        self.hook, self.secret, self.retry_seconds = hook, secret, retry_seconds
        self.issues: dict[str, dict[str, Any]] = {}
        self.first_number = 1
        self.no_edit: set[tuple[str, str]] = set()  # (account, key) without edit rights
        self.no_view: set[tuple[str, str]] = set()
        self.no_create: set[str] = set()  # accounts that can't create tickets
        self.levels = {"Epic": 2, "Feature": 1, "Story": 0, "Bug": 0}
        self.links: dict[str, tuple[str, str]] = {}  # (what blocks, what is blocked)
        self.links_turned = False  # whether creating a link takes the two sides the other way
        self.one_way: set[str] = set()  # statuses that nothing can be moved to
        self.codes: dict[str, str] = {}
        self.access: dict[str, str] = {}
        self.refresh: dict[str, str] = {}
        self._ids = itertools.count(10001)
        self._sending: set[asyncio.Task[None]] = set()
        self.app = self._routes()

    def add(self, key: str, kind: str, title: str, parent: str | None = None) -> dict[str, Any]:
        issue: dict[str, Any] = {
            "id": str(next(self._ids)),
            "key": key,
            "kind": kind,
            "title": title,
            "description": None,
            "parent": parent,
            "labels": [],
            "status": "1",
            "comments": [],
            "changes": [],
            "updated": datetime.now(UTC),
        }
        self.issues[key] = issue
        return issue

    @staticmethod
    def _touch(issue: dict[str, Any]) -> str:
        issue["updated"] = datetime.now(UTC)
        return str(issue["updated"].strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "+0000")

    def grant(self, account: str) -> str:
        token = uuid.uuid4().hex
        self.refresh[token] = account
        return token

    def _issue(self, key: str) -> dict[str, Any]:
        if key not in self.issues:
            raise HTTPException(404, "no such issue")
        return self.issues[key]

    def _fields(self, issue: dict[str, Any]) -> dict[str, Any]:
        return {
            "summary": issue["title"],
            "issuetype": {"name": issue["kind"]},
            "parent": {
                "key": issue["parent"],
                "fields": {"issuetype": {"name": self.issues[issue["parent"]]["kind"]}},
            }
            if issue["parent"] in self.issues
            else None,
            "labels": issue["labels"],
            "status": {
                "id": issue["status"],
                "name": STATUSES[issue["status"]][0],
                "statusCategory": {"key": STATUSES[issue["status"]][1]},
            },
        }

    def _change(self, issue: dict[str, Any], account: str, item: dict[str, Any]) -> None:
        entry: dict[str, Any] = {"id": str(next(self._ids)), "items": [item]}
        issue["changes"].append(
            entry | {"created": self._touch(issue), "author": {"accountId": account}}
        )
        self._emit(
            issue,
            {
                "webhookEvent": "jira:issue_updated",
                "user": {"accountId": account},
                "changelog": entry,
            },
        )

    def move(self, key: str, account: str, status: str) -> None:
        issue = self._issue(key)
        before, issue["status"] = issue["status"], status
        if before != status:
            self._change(issue, account, {"field": "status", "from": before, "to": status})

    def link(self, blocker: str, blocked: str, account: str) -> None:
        if (blocker, blocked) not in self.links.values():
            self.links[str(next(self._ids))] = (blocker, blocked)
            for key in (blocker, blocked):
                self._change(self._issue(key), account, {"field": "Link", "toString": "blocks"})

    def blocked_by(self, key: str) -> list[str]:
        return [a for a, b in self.links.values() if b == key]

    def _links(self, key: str) -> list[dict[str, Any]]:
        found = []
        for number, (blocker, blocked) in self.links.items():
            if key in (blocker, blocked):
                side = "inwardIssue" if key == blocked else "outwardIssue"
                other = self.issues[blocker if key == blocked else blocked]
                about = {"key": other["key"], "fields": self._fields(other)}
                kind = {"name": "Blocks", "inward": "is blocked by", "outward": "blocks"}
                found.append({"id": number, "type": kind, side: about})
        return found

    def _emit(self, issue: dict[str, Any], body: dict[str, Any]) -> None:
        payload = body | {
            "issue": {
                "id": issue["id"],
                "key": issue["key"],
                "fields": self._fields(issue),
            }
        }
        task = asyncio.create_task(self._send(json.dumps(payload).encode()))
        self._sending.add(task)
        task.add_done_callback(self._sending.discard)

    async def _send(self, body: bytes) -> None:
        headers = {
            "content-type": "application/json",
            "x-hub-signature": sign(self.secret, body),
            "x-atlassian-webhook-identifier": str(uuid.uuid4()),
        }
        for _ in range(6):  # the first attempt and five retries, like Jira
            try:
                answer = await self.hook.post("/webhooks/jira", content=body, headers=headers)
                if answer.status_code < 500 and answer.status_code not in {408, 409, 425, 429}:
                    return
            except httpx.TransportError:
                pass
            await asyncio.sleep(self.retry_seconds)

    def comment(self, key: str, account: str, body: Any, properties: Any = ()) -> dict[str, Any]:
        issue = self._issue(key)
        comment = {
            "id": str(next(self._ids)),
            "author": {"accountId": account},
            "created": self._touch(issue),
            "body": body,
            "properties": list(properties),
        }
        issue["comments"].append(comment)
        self._emit(issue, {"webhookEvent": "comment_created", "comment": comment})
        return comment

    def label(self, key: str, account: str, changes: list[dict[str, str]]) -> None:
        issue = self._issue(key)
        before = list(issue["labels"])
        for change in changes:
            if "remove" in change and change["remove"] in issue["labels"]:
                issue["labels"].remove(change["remove"])
            if "add" in change and change["add"] not in issue["labels"]:
                issue["labels"].append(change["add"])
        if before != issue["labels"]:
            item = {
                "field": "labels",
                "fromString": " ".join(before),
                "toString": " ".join(issue["labels"]),
            }
            self._change(issue, account, item)

    def _routes(self) -> FastAPI:
        app = FastAPI(title="Fake Jira", docs_url=None)
        api = "/rest/api/3"

        def who(request: Request) -> str:
            # People are named by this header; everything else is the factory's own account.
            return request.headers.get("x-fake-account", OWN)

        @app.get("/healthz")
        async def healthz() -> dict[str, str]:
            return {"status": "ok"}

        @app.get(api + "/issue/{key}")
        async def read(key: str) -> dict[str, Any]:
            issue = self._issue(key)
            fields = self._fields(issue) | {
                "project": {"id": "10000"},
                "description": issue["description"],
                "issuelinks": self._links(key),
            }
            return {"id": issue["id"], "key": key, "fields": fields}

        @app.get(api + "/project/{key}")
        async def project(key: str) -> dict[str, Any]:
            types = [{"name": n, "hierarchyLevel": v} for n, v in self.levels.items()]
            return {"key": key, "issueTypes": types}

        @app.post(api + "/issue", status_code=201)
        async def create(request: Request) -> dict[str, Any]:
            fields = (await request.json())["fields"]
            project = fields["project"]["key"]
            used = [int(k.split("-")[1]) for k in self.issues if k.startswith(project + "-")]
            key = fields.get("key") or f"{project}-{max(used, default=self.first_number - 1) + 1}"
            parent = (fields.get("parent") or {}).get("key")
            issue = self.add(key, fields["issuetype"]["name"], fields["summary"], parent)
            issue["labels"] = list(fields.get("labels", []))
            issue["description"] = fields.get("description")
            return {"id": issue["id"], "key": key}

        @app.put(api + "/issue/{key}", status_code=204)
        async def edit(key: str, request: Request) -> None:
            self.label(key, who(request), (await request.json())["update"]["labels"])

        @app.get(api + "/issue/{key}/transitions")
        async def transitions(key: str) -> dict[str, Any]:
            self._issue(key)
            ways = [{"id": f"1{s}", "to": {"id": s}} for s in STATUSES if s not in self.one_way]
            return {"transitions": ways}

        @app.post(api + "/issue/{key}/transitions", status_code=204)
        async def transition(key: str, request: Request) -> None:
            self.move(key, who(request), (await request.json())["transition"]["id"][1:])

        @app.post(api + "/issueLink", status_code=201)
        async def add_link(request: Request) -> None:
            body = await request.json()
            pair = [body["inwardIssue"]["key"], body["outwardIssue"]["key"]]
            if self.links_turned:
                pair.reverse()
            self.link(pair[0], pair[1], who(request))

        @app.delete(api + "/issueLink/{number}", status_code=204)
        async def remove_link(number: str) -> None:
            del self.links[number]

        @app.get(api + "/issue/{key}/comment")
        async def comments(key: str, startAt: int = 0, maxResults: int = 50) -> dict[str, Any]:  # noqa: N803
            every = list(reversed(self._issue(key)["comments"]))
            return {"comments": every[startAt : startAt + maxResults], "total": len(every)}

        @app.get(api + "/issue/{key}/changelog")
        async def changelog(key: str, startAt: int = 0, maxResults: int = 50) -> dict[str, Any]:  # noqa: N803
            every = self._issue(key)["changes"]
            return {"values": every[startAt : startAt + maxResults], "total": len(every)}

        @app.post(api + "/issue/{key}/comment", status_code=201)
        async def add_comment(key: str, request: Request) -> dict[str, Any]:
            body = await request.json()
            return self.comment(key, who(request), body["body"], body.get("properties", ()))

        @app.get(api + "/search/jql")
        async def search(jql: str, nextPageToken: int = 0) -> dict[str, Any]:  # noqa: N803
            if jql.startswith("project in "):
                names = jql.split("(")[1].split(")")[0].replace('"', "").split(", ")
                after = datetime.now(UTC) - timedelta(minutes=int(jql.split('"-')[1].split("m")[0]))
                recent = [
                    {"key": i["key"], "fields": self._fields(i)}
                    for i in self.issues.values()
                    if i["key"].split("-")[0] in names and i["updated"] >= after
                ]
                end = nextPageToken + 2  # small pages, so that paging is always tried
                more = {"nextPageToken": str(end)} if end < len(recent) else {}
                return {"issues": recent[nextPageToken:end]} | more
            wanted = jql.split('"')[1]
            if jql.startswith("parent = "):
                parts = [i for i in self.issues.values() if i["parent"] == wanted]
                return {"issues": [{"key": i["key"], "fields": self._fields(i)} for i in parts]}
            hits = [i for i in self.issues.values() if wanted in i["labels"]]
            return {"issues": [{"key": i["key"]} for i in hits]}

        def allowed(account: str, request: Request) -> dict[str, Any]:
            key = request.query_params.get("issueKey")
            if key:
                self._issue(key)
                if (account, key) in self.no_view:
                    raise HTTPException(404, "no such issue")
            refused = {
                "EDIT_ISSUES": (account, key) in self.no_edit,
                "CREATE_ISSUES": account in self.no_create,
            }
            names = request.query_params["permissions"].split(",")
            return {"permissions": {n: {"havePermission": not refused.get(n)} for n in names}}

        @app.get(api + "/mypermissions")
        async def own_permissions(request: Request) -> dict[str, Any]:
            return allowed(who(request), request)

        # --- what Atlassian's sign-in does ---

        def person(request: Request) -> str:
            token = request.headers.get("authorization", "").removeprefix("Bearer ")
            if token not in self.access:
                raise HTTPException(401, "unknown token")
            return self.access[token]

        @app.get("/authorize")
        async def choose(request: Request) -> HTMLResponse:
            query = html.escape(str(request.url.query))
            people = "".join(
                f'<p><a href="/authorize/as/{p}?{query}">Sign in as {p}</a></p>' for p in PEOPLE
            )
            return HTMLResponse(f"<h1>Fake Atlassian sign-in</h1>{people}")

        @app.get("/authorize/as/{account}")
        async def signed_in(account: str, redirect_uri: str, state: str) -> RedirectResponse:
            code = uuid.uuid4().hex
            self.codes[code] = account
            query = urlencode({"code": code, "state": state})
            return RedirectResponse(f"{redirect_uri}?{query}", status_code=303)

        @app.post("/oauth/token")
        async def token(request: Request) -> JSONResponse:
            body = await request.json()
            if body["grant_type"] == "refresh_token":
                account = self.refresh.pop(body["refresh_token"], None)
            else:
                account = self.codes.pop(body["code"], None)
            if account is None:
                return JSONResponse({"error": "invalid_grant"}, status_code=403)
            access = uuid.uuid4().hex
            self.access[access] = account
            return JSONResponse(
                {"access_token": access, "refresh_token": self.grant(account), "expires_in": 3600}
            )

        @app.get("/oauth/token/accessible-resources")
        async def sites(request: Request) -> list[dict[str, str]]:
            person(request)
            return [{"id": CLOUD_ID}]

        @app.get(f"/ex/jira/{CLOUD_ID}{api}/myself")
        async def myself(request: Request) -> dict[str, str]:
            account = person(request)
            return {"accountId": account, "displayName": account.title()}

        @app.get(f"/ex/jira/{CLOUD_ID}{api}/mypermissions")
        async def permissions(request: Request) -> dict[str, Any]:
            return allowed(person(request), request)

        return app


def create() -> FastAPI:
    hook = httpx.AsyncClient(base_url=os.environ["GATEWAY_URL"], timeout=10)
    fake = FakeJira(hook, os.environ["JIRA_WEBHOOK_SECRETS"].split(",")[0])
    # Tickets live in memory, but the factory remembers their keys. Never reuse one.
    fake.first_number = int(time.time()) - 1_700_000_000
    return fake.app
