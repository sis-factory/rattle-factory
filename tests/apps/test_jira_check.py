import httpx

from apps.jira_check import read_values, report
from apps.settings import Settings

SITE = "/ex/jira/00000000-0000-4000-8000-000000000000"


def test_common_mistakes_are_explained():
    text = f"JIRA_URL = 'https://x.atlassian.net{SITE}'\nJIRA_SERVICE_ACCOUNT_ID=ATSTTabc=\n"
    values, advice = read_values(text)
    assert values["JIRA_TOKEN"] == "ATSTTabc="
    assert values["JIRA_URL"] == f"https://api.atlassian.com{SITE}"
    assert len(advice) == 2 and "ATSTTabc" not in " ".join(advice)
    right = f"JIRA_URL=https://api.atlassian.com{SITE}\nJIRA_TOKEN=ATSTTabc\n"
    assert read_values(right)[1] == []


async def told(answers):
    def jira(request):
        assert request.method == "GET" and request.headers["authorization"] == "Bearer t"
        assert request.url.path.startswith(f"{SITE}/rest/api/3/")
        status, body = answers[request.url.path.rsplit("/", 1)[1]]
        return httpx.Response(status, json=body)

    values = {"JIRA_URL": f"https://api.atlassian.com{SITE}", "JIRA_TOKEN": "t"}
    async with Settings(values).jira_http() as http:
        http._transport = httpx.MockTransport(jira)
        return " | ".join(await report(http))


async def test_what_is_missing_is_named():
    me = (200, {"displayName": "Factory", "accountId": "1"})
    kinds = [{"name": "Epic"}, {"name": "Story"}]
    projects = (200, {"values": [{"key": "SHOP", "issueTypes": kinds}]})
    names = "BROWSE_PROJECTS ADD_COMMENTS EDIT_ISSUES CREATE_ISSUES LINK_ISSUES TRANSITION_ISSUES"
    held = {name: {"havePermission": name != "LINK_ISSUES"} for name in names.split()}
    assert "no rights" in await told({"myself": (401, {"message": "scope does not match"})})
    assert "refuses" in await told({"myself": (401, {"message": "no"})})
    assert "no project" in await told({"myself": me, "search": (200, {"values": []})})
    answers = {"myself": me, "search": projects, "mypermissions": (200, {"permissions": held})}
    assert "SHOP: MISSING: link tickets" in await told(answers)
    held["LINK_ISSUES"]["havePermission"] = True
    assert "SHOP: ok" in await told(answers)
