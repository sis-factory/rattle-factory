"""Send a fake ticket through the whole factory, as people would. Used by ./cluster check."""

import asyncio
import os
import time

import httpx

from apps.settings import load_settings

ANN, OLU = {"x-fake-account": "ann"}, {"x-fake-account": "olu"}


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
        "Let customers download their invoices",
        "Customers of our web shop ask support for copies of invoices. Signed-in customers should"
        " see their own invoices of the last two years and download each as a PDF. The PDFs exist.",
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

    def check_order() -> None:
        """Open two pull requests; only the one whose turn it is may be merged."""
        repo = settings.projects["DEMO"].repo
        with httpx.Client(base_url=f"{os.environ['GITHUB_URL']}/repos/{repo}", timeout=10) as code:
            for head, base, wanted in (
                (f"feature/{epic}", "main", "failure"),
                (f"story/{story}", f"feature/{epic}", "success"),
            ):
                pull = code.post("/pulls", json={"head": head, "base": base}).raise_for_status()
                sha, number = pull.json()["head"]["sha"], pull.json()["number"]
                until = time.monotonic() + 60
                while not (found := code.get(f"/commits/{sha}/statuses").json()):
                    if time.monotonic() > until:
                        raise SystemExit(f"FAILED: no order check on {head}")
                    time.sleep(0.3)
                merged = code.put(f"/pulls/{number}/merge").is_success
                print(f"  {head} into {base}: {found[0]['description']}", flush=True)
                if found[0]["state"] != wanted or merged != (wanted == "success"):
                    raise SystemExit(f"FAILED: {head} was {found[0]['state']}, merged: {merged}")

    if not rules.stories_into_tasks:
        wait_for(story, "worked on as a whole", ANN)
        check_order()
        print("ok: a ticket went from epic to a story that is worked on as a whole")
        return
    design = wait_for(story, "tasks to approve (7)", ANN)
    say(story, "@ai approve 1", ANN)
    wait_for(story, "Approved tasks: 1.", ANN)
    check_order()
    if os.environ.get("SHOW"):
        print("\n--- the plan ---\n" + plan + "\n\n--- the design ---\n" + design)
    print("ok: a ticket went from epic to approved tasks")


if __name__ == "__main__":
    main()
