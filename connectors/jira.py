"""Jira Cloud through its REST API. Nothing outside this file knows Jira's field names."""

import hashlib
from typing import Any

import httpx

from contracts.models import ItemRef, Linked
from contracts.states import ItemKind
from decisions.order import project_of

_MARK = "software-factory"
_PARENTS = {"epic", "feature"}


def _is_done(fields: dict[str, Any]) -> bool:
    return bool(fields["status"]["statusCategory"]["key"] == "done")


def _linked(issue: dict[str, Any]) -> Linked:
    fields = issue["fields"]
    parent = fields["issuetype"]["name"].lower() in _PARENTS
    kind = ItemKind.EPIC if parent else ItemKind.STORY
    return Linked(key=issue["key"], kind=kind, done=_is_done(fields))


def _document(text: str) -> dict[str, Any]:
    lines = [line for line in text.split("\n") if line.strip()]
    return {
        "type": "doc",
        "version": 1,
        "content": [{"type": "paragraph", "content": [{"type": "text", "text": x}]} for x in lines],
    }


def _text(node: Any) -> str:
    if not isinstance(node, dict):
        return str(node or "")
    own = str(node.get("text", ""))
    inner = "".join(_text(child) for child in node.get("content", []))
    return own + inner + ("\n" if node.get("type") == "paragraph" else "")


class JiraTickets:
    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http

    async def _call(self, method: str, path: str, **kwargs: Any) -> Any:
        answer = await self._http.request(method, f"/rest/api/3/{path}", **kwargs)
        answer.raise_for_status()
        return answer.json() if answer.content else None

    async def comment(self, key: str, text: str, dedupe_key: str) -> None:
        # A retry after a lost reply must not post twice, so look for our own mark first.
        recent = await self._call(
            "GET",
            f"issue/{key}/comment",
            params={"orderBy": "-created", "maxResults": 50, "expand": "properties"},
        )
        for old in recent["comments"]:
            for prop in old.get("properties", []):
                if prop["key"] == _MARK and prop["value"] == {"id": dedupe_key}:
                    return
        mark = [{"key": _MARK, "value": {"id": dedupe_key}}]
        body = {"body": _document(text), "properties": mark}
        await self._call("POST", f"issue/{key}/comment", json=body)

    async def swap_label(self, key: str, remove: str | None, add: str | None) -> None:
        changes = [{"remove": remove}] if remove else []
        changes += [{"add": add}] if add else []
        await self._call("PUT", f"issue/{key}", json={"update": {"labels": changes}})

    async def create_child(
        self, parent: ItemRef, title: str, detail: str, dedupe_key: str, *, feature: bool
    ) -> str:
        label = "factory-" + hashlib.sha256(dedupe_key.encode()).hexdigest()[:16]
        found = await self._call(
            "GET",
            "search/jql",
            params={"jql": f'labels = "{label}"', "fields": "key", "maxResults": 1},
        )
        if found["issues"]:
            return str(found["issues"][0]["key"])
        fields = {
            "project": {"key": project_of(parent.jira_key)},
            "issuetype": {"name": "Feature" if feature else "Story"},
            "parent": {"key": parent.jira_key},
            "summary": title,
            "description": _document(detail) if detail.strip() else None,
            "labels": [label],
        }
        return str((await self._call("POST", "issue", json={"fields": fields}))["key"])

    async def is_feature(self, key: str) -> bool:
        issue = await self._call("GET", f"issue/{key}", params={"fields": "issuetype"})
        return str(issue["fields"]["issuetype"]["name"]).lower() == "feature"

    async def has_features(self, key: str) -> bool:
        """Whether this ticket's project has a Feature level between Epic and Story."""
        project = await self._call("GET", f"project/{project_of(key)}")
        level = {t["name"].lower(): t.get("hierarchyLevel", 0) for t in project["issueTypes"]}
        if not {"epic", "feature", "story"} <= level.keys():
            return False
        return bool(level["story"] < level["feature"] < level["epic"])

    async def service_account_can_edit(self, key: str) -> bool:
        wanted = "BROWSE_PROJECTS,EDIT_ISSUES"
        answer = await self._call(
            "GET", "mypermissions", params={"issueKey": key, "permissions": wanted}
        )
        return all(p["havePermission"] for p in answer["permissions"].values())

    async def read(self, key: str) -> str:
        issue = await self._call("GET", f"issue/{key}", params={"fields": "summary,description"})
        return f"{issue['fields']['summary']}\n{_text(issue['fields'].get('description'))}".strip()

    async def _fields(self, key: str, fields: str) -> dict[str, Any]:
        issue = await self._call("GET", f"issue/{key}", params={"fields": fields})
        return dict(issue["fields"])

    async def ancestors(self, key: str) -> list[str]:
        found: list[str] = []
        while len(found) < 5:
            parent = (await self._fields(found[-1] if found else key, "parent")).get("parent")
            if not parent or parent["fields"]["issuetype"]["name"].lower() not in _PARENTS:
                break
            found.append(str(parent["key"]))
        return found

    async def is_done(self, key: str) -> bool:
        return _is_done(await self._fields(key, "status"))

    async def children(self, key: str) -> list[Linked]:
        found: list[Linked] = []
        more: dict[str, str] = {}
        while True:
            page = await self._call(
                "GET",
                "search/jql",
                params={"jql": f'parent = "{key}"', "fields": "issuetype,status", **more},
            )
            for issue in page["issues"]:
                one = _linked(issue)
                if not one.done and await self.is_done(one.key):
                    # Jira's search can be some seconds behind, and the ticket itself isn't.
                    one = one.model_copy(update={"done": True})
                found.append(one)
            if not page.get("nextPageToken"):
                return found
            more = {"nextPageToken": page["nextPageToken"]}

    async def _blocking_links(self, key: str) -> list[dict[str, Any]]:
        """Links of the kind "is blocked by": Jira names the other ticket inwardIssue then."""
        links = (await self._fields(key, "issuelinks"))["issuelinks"]
        return [x for x in links if x["type"]["name"] == "Blocks" and "inwardIssue" in x]

    async def blockers(self, key: str) -> list[Linked]:
        return [_linked(link["inwardIssue"]) for link in await self._blocking_links(key)]

    async def set_blockers(self, key: str, wanted: set[str], among: set[str]) -> None:
        """Only links between the given tickets change; others, made by people, stay."""
        for link in await self._blocking_links(key):
            other = link["inwardIssue"]["key"]
            if other in among - wanted:
                await self._call("DELETE", f"issueLink/{link['id']}")
        missing = wanted - {one.key for one in await self.blockers(key)}
        for other in sorted(missing):
            await self._link(inward=other, outward=key)
            if other not in {one.key for one in await self.blockers(key)}:
                # Jira's documentation isn't clear about which side blocks, so it is checked.
                for link in await self._blocking_links(other):
                    if link["inwardIssue"]["key"] == key:
                        await self._call("DELETE", f"issueLink/{link['id']}")
                await self._link(inward=key, outward=other)

    async def _link(self, inward: str, outward: str) -> None:
        body = {
            "type": {"name": "Blocks"},
            "inwardIssue": {"key": inward},
            "outwardIssue": {"key": outward},
        }
        await self._call("POST", "issueLink", json=body)

    async def move_back(self, key: str, status: str) -> bool:
        """False if this project's workflow has no way back to that status."""
        ways = (await self._call("GET", f"issue/{key}/transitions"))["transitions"]
        way = next((w["id"] for w in ways if w["to"]["id"] == status), None)
        if way is None:
            return False
        await self._call("POST", f"issue/{key}/transitions", json={"transition": {"id": way}})
        return True
