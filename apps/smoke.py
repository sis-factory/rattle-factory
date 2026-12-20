"""Send a fake ticket through the whole factory, as people would. Used by ./cluster check."""

import asyncio
import os
import time
from base64 import b64decode

import httpx

from apps.settings import load_settings

ANN, OLU = {"x-fake-account": "ann"}, {"x-fake-account": "olu"}


def _first(code: httpx.Client) -> str:
    return str(code.get("/git/ref/heads/main").json()["object"]["sha"])


def main() -> None:
    settings = asyncio.run(load_settings())
    rules = settings.projects["DEMO"].rules
    print("  " + settings.describe_agents(), flush=True)
    jira = httpx.Client(base_url=os.environ["JIRA_URL"] + "/rest/api/3", timeout=10)

    def new(title: str, text: str) -> str:
        fields = {
            "project": {"key": "DEMO"},
            "issuetype": {"name": "Epic"},
            "summary": title,
            "description": text,
        }
        answer = jira.post("/issue", json={"fields": fields}).raise_for_status()
        return str(answer.json()["key"])

    def say(key: str, text: str, who: dict[str, str]) -> None:
        jira.post(f"/issue/{key}/comment", json={"body": text}, headers=who).raise_for_status()

    def wait_for(key: str, text: str, who: dict[str, str]) -> str:
        """Wait for a reply. Real agents may ask something first, so answer them."""
        until = time.monotonic() + 600
        seen: set[str] = set()
        while time.monotonic() < until:
            comments = jira.get(f"/issue/{key}/comment").raise_for_status().json()["comments"]
            for comment in reversed(comments):
                body = comment["body"]
                if not isinstance(body, dict) or comment["id"] in seen:
                    continue
                seen.add(comment["id"])
                plain = "\n".join(p["content"][0]["text"] for p in body["content"])
                print(f"  {key}: {plain.splitlines()[0]}", flush=True)
                if text in plain:
                    return plain
                if "needs help (29)" in plain or "Not done" in plain:
                    raise SystemExit(f"FAILED: {plain}")
                if "question open (5)" in plain:
                    say(key, "@ai answer Choose the simplest option for each question.", who)
            time.sleep(0.3)
        raise SystemExit(f"FAILED: {key} never said {text!r}")

    def link(account: str) -> None:
        """Link a Jira account as a person does in the browser."""
        with httpx.Client(timeout=10) as browser:
            start = browser.get("http://linker:8080/link/start")
            there = httpx.URL(start.headers["location"]).query.decode()
            signed_in = browser.get(f"{os.environ['JIRA_URL']}/authorize/as/{account}?{there}")
            back = httpx.URL(signed_in.headers["location"]).query.decode()
            browser.get(f"http://linker:8080/link/done?{back}").raise_for_status()
        print(f"  {account} linked their Jira account", flush=True)

    for account in ("ann", "olu"):
        link(account)
    epic = new(
        "List a customer's recent invoices",
        "Customers ask support which invoices they have. Our shop is a small Python package that"
        " keeps everything in memory, without a website, database or sign-in, and it stays so. Add"
        " a method to its invoice book that gives one customer's invoices of the last two years,"
        " newest first. One story with one task is enough.",
    )

    def split(key: str, into: str) -> tuple[str, str]:
        """Have a plan made and approved. Gives the plan and the first ticket it created."""
        say(key, "@ai start", OLU)
        plan = wait_for(key, "plan to approve (1)", OLU)
        say(key, "@ai approve", OLU)
        made = wait_for(key, f"{into} created: ", OLU)
        return plan, made.split(" created: ")[1].split(".")[0].split(",")[0]

    if rules.epics_into_features:
        _, epic = split(epic, "Features")
    plan, story = split(epic, "Stories")
    change = {"update": {"labels": [{"add": "ai"}]}}
    jira.put(f"/issue/{story}", json=change, headers=ANN).raise_for_status()

    repo = settings.projects["DEMO"].repo
    code = httpx.Client(base_url=f"{os.environ['GITHUB_URL']}/repos/{repo}", timeout=10)

    def pull_for(head: str, base: str) -> tuple[int, str]:
        pull = code.post("/pulls", json={"head": head, "base": base}).raise_for_status().json()
        return pull["number"], pull["head"]["sha"]

    def try_merge(pull: tuple[int, str], wanted: str) -> None:
        """Wait for the order check to say what it should; a merge must then work, or be refused."""
        number, sha = pull
        until = time.monotonic() + 60
        while (s := code.get(f"/commits/{sha}/statuses").json()[:1]) == [] or (
            s[0]["state"] != wanted
        ):
            if time.monotonic() > until:
                raise SystemExit(f"FAILED: pull request {number} never was: {wanted}. Now: {s}")
            time.sleep(0.3)
        merged = code.put(f"/pulls/{number}/merge").is_success
        print(f"  pull request {number}: {s[0]['description']}; merged: {merged}", flush=True)
        if merged != (wanted == "success"):
            raise SystemExit(f"FAILED: pull request {number} was merged: {merged}")

    if not rules.stories_into_tasks:
        wait_for(story, "worked on as a whole", ANN)
        try_merge(pull_for(f"feature/{epic}", "main"), "failure")
        try_merge(pull_for(f"story/{story}", f"feature/{epic}"), "success")
        print("ok: a ticket went from epic to a story that is worked on as a whole")
        return
    design = wait_for(story, "tasks to approve (7)", ANN)
    say(story, "@ai approve 1", ANN)
    wait_for(story, "Approved tasks: 1.", ANN)
    ready = wait_for(story, "Task 1 is ready for review", ANN)
    number = int(ready.splitlines()[0].rsplit("/", 1)[1])
    task = next(p for p in code.get("/pulls").json() if p["number"] == number)
    if task["base"]["ref"] != f"story/{story}":
        raise SystemExit(f"FAILED: the task would be merged into {task['base']['ref']}")
    whole = pull_for(f"story/{story}", f"feature/{epic}")
    try_merge(whole, "failure")  # its task comes first
    try_merge((number, task["head"]["sha"]), "success")
    wait_for(story, "Task 1 is merged", ANN)
    try_merge(whole, "success")
    if os.environ.get("SHOW"):
        print("\n--- the plan ---\n" + plan + "\n\n--- the design ---\n" + design)
        print("\n--- the pull request ---\n" + ready)
        files = code.get(f"/git/trees/{task['head']['sha']}").json()["tree"]
        old = {f["sha"] for f in code.get("/git/trees/" + _first(code)).json()["tree"]}
        for one in files:
            if one["sha"] not in old:
                text = b64decode(code.get(f"/git/blobs/{one['sha']}").json()["content"]).decode()
                print(f"\n--- {one['path']}\n{text}")
    print("ok: a ticket went from epic to a merged pull request")


if __name__ == "__main__":
    main()
