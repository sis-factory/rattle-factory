"""Shows what the factory's Jira login may do. It only reads.   ./cluster jira local"""

import asyncio
import re
import sys

import httpx

from apps.settings import Settings

_NEEDED = {
    "BROWSE_PROJECTS": "see tickets",
    "ADD_COMMENTS": "comment",
    "EDIT_ISSUES": "change labels",
    "CREATE_ISSUES": "create stories",
    "LINK_ISSUES": "link tickets",
    "TRANSITION_ISSUES": "move tickets back",
}
_SCOPES = "read:jira-work, write:jira-work and read:jira-user"


def read_values(text: str) -> tuple[dict[str, str], list[str]]:
    """The settings, and what should be written differently in .env."""
    values, advice = {}, []
    for line in text.splitlines():
        if found := re.fullmatch(r"\s*(\w+)\s*=\s*(.*?)\s*", line):
            values[found[1]] = found[2].strip("\"'")
    account = values.get("JIRA_SERVICE_ACCOUNT_ID", "")
    if account.startswith("ATSTT") and not values.get("JIRA_TOKEN"):
        values["JIRA_TOKEN"] = account
        advice.append("JIRA_SERVICE_ACCOUNT_ID holds the token. Rename that line to JIRA_TOKEN.")
    site = re.fullmatch(
        r"https://[\w.-]+\.atlassian\.net(/ex/jira/[0-9a-f-]{36})/?", values.get("JIRA_URL", "")
    )
    if site:
        values["JIRA_URL"] = "https://api.atlassian.com" + site[1]
        advice.append(f"JIRA_URL should be {values['JIRA_URL']}")
    return values, advice


async def report(http: httpx.AsyncClient) -> list[str]:
    me = await http.get("/rest/api/3/myself")
    if me.status_code == 401 and "scope" in me.text:
        return [f"MISSING: the token is accepted but has no rights. It needs {_SCOPES}."]
    if me.status_code in {401, 403, 404}:
        return [f"FAILED: Jira refuses this login ({me.status_code})."]
    me.raise_for_status()
    lines = [f"signed in as {me.json()['displayName']}, account {me.json()['accountId']}"]
    found = await http.get("/rest/api/3/project/search", params={"expand": "issueTypes"})
    if found.status_code != 200 or not found.json()["values"]:
        return [*lines, "MISSING: it sees no project. Add the account to your project in Jira."]
    for project in found.json()["values"]:
        key = project["key"]
        asked = {"projectKey": key, "permissions": ",".join(_NEEDED)}
        answer = await http.get("/rest/api/3/mypermissions", params=asked)
        answer.raise_for_status()
        held = answer.json()["permissions"]
        missing = [what for name, what in _NEEDED.items() if not held[name]["havePermission"]]
        kinds = {kind["name"].lower() for kind in project.get("issueTypes", [])}
        missing += [f"the ticket type {kind}" for kind in ("epic", "story") if kind not in kinds]
        lines.append(f"{key}: {'MISSING: ' + ', '.join(missing) if missing else 'ok'}")
    return lines


async def main() -> None:
    values, advice = read_values(sys.stdin.read())
    async with Settings(values).jira_http() as http:
        print(*advice, *await report(http), sep="\n")


if __name__ == "__main__":
    asyncio.run(main())
