# Rattle Factory: Jira-driven, Entra-governed, sandboxed

## Decisions I need from you
1. **Rattle build machine.** Solved: it runs on this Mac, in its own Podman machine, with a prebuilt compiler. Podman runs one machine at a time, so using it means pausing the factory.
2. **Jira and code host.** Decided: Jira Cloud and GitHub.
3. **"Ledge".** I have no record of that discussion. I read it as an image registry holding each repo's sandbox image. Right?
4. **Third role.** Your two agents plan, but something must write the code. I'd add a coding runner inside the sandbox, not a third planning agent. OK?

## Your questions answered
- **Does the service account limit me to my access?** Not by itself: Jira only sees the service account's rights. We check yours first, and allow only what your Entra role, your own Jira and GitHub access, and the service account all permit.
- **How do we know it's you?** You sign in with Entra once and link your Jira and GitHub accounts. Unlinked users are refused, with a reply on the ticket.
- **How does Jira reach Temporal?** Jira webhook → our gateway → Temporal signal. The gateway checks the signature, drops duplicates, checks permission, then starts or wakes the workflow. Nothing polls Jira.
- **Is LiteLLM the right control plane?** Not for all connections. It is mainly a model gateway, and had critical security holes in 2026. I'd use agentgateway for model and tool traffic. Sandboxes have no network at all.

## Moving to Rattle
- **Agreed on 20 December 2026:** Rattle becomes the main language, and all the Python may be rewritten. It is an unmaintained research preview that its makers advise against for production; that risk is accepted.
- **One part at a time.** The factory works after every step. Python stays until the Rattle version of a part passes the same tests; removing it needs your OK.
- **Stays as it is:** the browser UI in TypeScript (Rattle can't run in a browser), Postgres, OpenBao, Kubernetes and Podman.
- **"Proven"** means a full build with no proofs skipped and no added axioms, and a deliberate bug that the proof refuses. Proofs cover our own code, not what Jira, GitHub, Claude or Postgres do. No C code, because then no proof covers the finished program.

Order of work:
0. **Done:** the smallest coding version, in Python, with its decisions in `decisions/coding.py` as pure functions. It is tested with the real Claude on a made-up shop, and against a stand-in for GitHub. No large new Python features after that without asking.
1. **Done:** a Rattle program runs inside the factory's cluster. Rattle only makes x86-64 programs and this Mac's cluster is ARM, but the emulator (QEMU) in Podman's machine runs them. All 1,474,560 answers took about 0.06 seconds and 18 MB.
2. **Done:** an action needs a yes from both Python and Rattle. It is refused if they disagree or Rattle is down. The proof refused four deliberate bugs.
3. Port the other rules: moves and the state diagram, cost limit, `order.py`, `reopening.py`, `commands.py` and the coding decisions. Each is proven and compared with Python, and then Rattle decides alone.
4. The basics in Rattle: JSON, HTTP and Postgres access. The community project rattle-web is reviewed before any of it is used.
5. The gateway, then the Jira, GitHub and Claude connectors, then `security/`.
6. The orchestrator last. Temporal has no known Rattle library, so first a proposal to replace it, such as a small durable job queue in Postgres.

TLS and cryptography are never our own code. How signature checks are done is still to be proposed.

## Clone and run (goal, agreed on 20 December 2026)
Anyone can clone the repository, run `./cluster up local` and get a working demo with the Rattle parts, without installing Rattle or Bazel and without running proofs. This starts once Rattle permissions work inside the cluster.
1. GitHub Actions on x86-64 builds, proves, tests and compares with Python on every change, and publishes nothing if a proof fails. First check that the runner has enough memory and disk: proofs officially need 16 GB.
2. Container images are published, pinned by digest, with a record of the commit they came from. `./cluster up local` uses them, and builds locally only if the code was changed.
3. We keep our own copy of the pinned Rattle compiler and source, with checksums and licence notices. "Latest" is never downloaded.
4. `rattle/` becomes its own Bazel module, so it no longer has to be copied into Rattle's source.
5. `./cluster prove` runs the whole toolchain in a container. If the computer has too little memory it says so clearly, and GitHub does the proof instead.
6. ARM computers are recognised and x86-64 emulation is set up by itself. Check whether the finished programs need AVX2.
7. Missing tools are offered for installation, after asking.
8. Tested on clean machines: Apple Mac, Linux, and Windows with WSL. The README says which ones were really tested.
9. The licence is MIT. Demo mode works without any keys or accounts.

Status on 20 December 2026:
- Done: 1 and 4. GitHub proves the rules from scratch in about 12 minutes and gets exactly the stored program.
- Mostly done: 5 (`./cluster prove` says when memory is too small; a full proof inside that container is untested), 6 (the emulator is checked for, not installed) and 7 (Homebrew on a Mac only).
- 8: works on this Mac and, on every change, on empty Ubuntu 24.04 machines at GitHub (x86-64 and ARM). Linux needs `sudo`, because only the administrator may set gVisor's limits. Windows with WSL and Macs with Intel chips are untested.
- Open: 2 and 3. Until 2 is done, the finished program is kept in `rattle/built/`. Images aren't published without your OK.
- The 3D view is back as a demo with made-up tickets in `3d-view/`. It isn't connected to the running factory yet.

## State tree (for your approval)
Drawn as a diagram: https://claude.ai/artifact/Ekc3T1vpJMA5pbdRWvuFwh
States 1-6 are yours; I added the rest. **[WAIT]** means nothing happens until the named person acts.

```
EPIC / FEATURE: PLANNING
0  Drafting plan            starts with "@ai start", or a story was sent back (32)
|  |- has a question ------> 5 -> 6 -> back to 0
|  `- plan is ready -------> 1
1  Plan awaiting approval   [WAIT: product owner]
|  |- "@ai changes ..." ---> 0
|  |- "@ai reject" --------> 31 Cancelled
|  `- "@ai approve" -------> 2
2  Stories created in Jira  each story goes to 3
   `- every story Done or Cancelled -> 26

STORY: DESIGN
3  Story waiting            [WAIT: architect]  nothing runs, no time limit
|  |- "@ai send back ..." -> 32
|  `- architect adds the "ai" label -> 4
4  AI started               label changes from "ai" to "ai-routed"; architect agent writes design
|  |- has a question ------> 5
|  `- design is ready -----> 7
5  Question open            [WAIT: person asked]
|  |- up to 30 min: agent and sandbox stay ready
|  |- after 30 min: sandbox deleted, context kept, still waiting
|  `- "@ai answer ..." ----> 6
6  Question answered        access rechecked, context restored
|  `- returns to the state that asked: 0, 4, 11, 16 or 18
7  Design and tasks awaiting approval   [WAIT: architect]
|  |- "@ai changes ..." ---> 4, the story is clear but the design is not right
|  |- "@ai send back ..." -> 32, the story itself is not clear
|  |- "@ai reject" --------> 31 Cancelled
|  `- "@ai approve" or "@ai approve 1-2" -> 8
8  Story in delivery        approved tasks go to 10, the others to 9
   `- every task Merged or Cancelled -> 23

32 Sent back to requirements   story stops; its epic goes to 0 with your reason
   `- product owner approves the revised plan in 1 -> story updated in 2 -> 3

TASK: CODING
9  Held                     [WAIT: architect]  not approved yet
|  |- "@ai send back ..." -> 32, merged tasks stay merged
|  `- earlier batch merged AND "@ai approve 3-5" -> 10
10 Queued                   waits for a free sandbox or a task it depends on
|  `- ready ---------------> 11
11 Coding in sandbox
|  |- has a question ------> 5 -> 6 -> back to 11
|  `- code is ready -------> 12
12 Factory checks           locked tests, security, lint; before any push
|  |- failed --------------> 11, or 17 if it was a correction
|  |- failed twice --------> 29 Needs help
|  `- passed --------------> 13

TASK: PULL REQUEST
13 PR open, CI running      PR linked to the ticket, reviewer told in Teams
|  |- CI failed -----------> 11, or 17 if it was a correction
|  |- CI failed twice -----> 29 Needs help
|  `- CI passed -----------> 14
14 Awaiting review          [WAIT: human reviewer]
|  |- comment without @ai -> stays in 14; humans are talking
|  |- "@ai" + a question --> 15, on a code line or the whole PR
|  |- "@ai" + a change ----> 16, on a code line or the whole PR
|  |- human pushes code ---> 13
|  |- conflicts with main -> 18
|  |- reviewer approves ---> 19
|  `- closed, not merged --> 21
15 Answering on the PR      explains only, never changes code
|  `- reply posted --------> back to the state it was asked in
16 Correction requested     reads all comments in that review together
|  |- unclear or comments disagree -> 5 -> 6 -> back to 16
|  |- goes beyond the approved design -> 7
|  `- clear ---------------> 17
17 Correcting               same branch and saved context, new sandbox if needed
|  |- sixth try on one comment -> 29 Needs help
|  `- done ----------------> 12 -> 13 -> 14, with a reply on each comment
18 Updating from main       resolves the conflict and reruns the tests
|  |- can't decide safely -> 5 -> 6 -> back to 18
|  `- resolved ------------> 13
19 Approved, awaiting merge [WAIT: person allowed to merge]
|  |- any new code --------> 13, and a new review is needed
|  |- "@ai" + a question --> 15 -> back to 19
|  |- "@ai" + a change ----> 16
|  |- conflicts with main -> 18
|  |- closed, not merged --> 21
|  `- human merges --------> 20
20 Merged                   sandbox deleted, Jira updated, next batch can be approved
|  `- merge reverted or defect reported -> 22
21 PR closed unmerged       [WAIT: architect]
|  |- "@ai retry" ---------> 10, new PR that uses the review feedback
|  |- "@ai redesign" ------> 4
|  `- "@ai cancel" --------> 31 Cancelled
22 Reopened after merge     [WAIT: architect]
|  |- "@ai fix ..." -------> 10, new PR
|  `- "@ai cancel" --------> 31 Cancelled

STORY AND EPIC: FINISHING
23 Checking whole story     acceptance tests run on the merged code
|  |- failed --------------> 7, with proposed fix tasks
|  `- passed --------------> 24
24 Story awaiting acceptance [WAIT: product owner]
|  |- "@ai changes ..." ---> 4
|  `- "@ai accept" --------> 25
25 Story Done
26 Epic awaiting acceptance [WAIT: product owner]
|  |- "@ai changes ..." ---> 0, to plan the missing stories
|  `- "@ai accept" --------> 27
27 Epic Done

FROM ANY ACTIVE STATE
28 Paused                   "@ai stop", or a person removes "ai-routed"
|  `- "@ai resume" --------> back to the same state
29 Needs help               error, or a limit on cost, time or retries reached
|  |- "@ai retry" ---------> back to the last saved step
|  `- human finishes the branch -> 13
30 Expired                  30 days in a waiting state, except state 3
|  `- "@ai restart" within 30 more days -> last saved step
31 Cancelled                "@ai cancel" or a rejection
|  `- "@ai reopen" --------> 33
33 Reopening                [WAIT: person reopening]  asks questions, no work starts
   |- answer unclear or incomplete -> asks again, stays in 33
   |- "@ai cancel" --------> 31
   `- "@ai confirm" on the summary, then:
      |- epic or feature --------------> 0
      |- story is unclear or changed --> 32
      |- design must change -----------> 4
      |- nothing changed, task was approved -> 10
      `- nothing changed, not yet approved --> 7, or 9 for a held task
```

**Rules**
- Each move needs the right role in Entra and is recorded: who, when, from and to. Any other move is refused, with a reply where it was asked.
- `@ai` works the same in Jira, PR comments and Teams. On a PR, the commenter's linked GitHub account is checked first.
- To request many corrections at once, leave normal review comments and tag `@ai` in the review summary (see "Talking to the AI on the code").
- If an approved plan or design is edited, it returns to 1 or 7 for a new approval.
- If the repo works on the story itself, states 9-22 are the same, but appear as a checklist on the story instead of new Jira tasks.
- **Labels.** Adding `ai` to a story, or to a single task or bug, asks the factory to pick it up. Jira's webhook reports it, so nothing polls. Once access is checked and the work is accepted, the factory replaces `ai` with `ai-routed`, so nothing is picked up twice. If access is refused, `ai` stays and the reply says why.
- A task or bug without a story starts at 4 in the same way. Tasks the factory creates get `ai-routed` once they are approved.
- A story sent back loses `ai-routed`. After the revised plan is approved, the architect adds `ai` again.
- These labels, when a person adds or removes them, are the one exception to "only `@ai` messages (or the bot's buttons in Teams) are commands". Other text is treated as data.
- Your Jira board keeps its own columns. The factory state goes in one separate field and drives the 3D view.
- **Sending a story back** needs a written reason and the send-back right, which architects and product owners have by default. The requirements agent revises only that story and any others it affects. Other stories carry on; an affected one that is already running is paused (28) until the revised plan is approved.
- Humans review and merge; the factory never does. Designs use Mermaid, posted to Jira as images because Jira doesn't draw Mermaid itself.

**Please confirm these choices**
1. The architect, not the product owner, approves the design and tasks in state 7.
2. The next batch needs both a merge **and** a new approval; merging alone doesn't start it.
3. Two failed check rounds, or more than five tries on the same PR comment, then a human is asked.
4. Removing the `ai-routed` label pauses the story instead of cancelling it.
5. The product owner accepts each finished story (24) and the epic (26). If that is too much, we keep only the epic.
6. An expired or paused task leaves its PR open; the factory never closes a PR itself.

## State in the Pydantic record
- Epic, story and task each have their own named states, so a story can't be logged with a task's state. Names are logged with the number, such as `task.coding` (11).
- The model rejects any move that isn't in the tree. A refused command is logged too, with the reason.

```python
class StateChange(BaseModel, frozen=True):
    schema_version: int
    event_id: UUID
    correlation_id: UUID            # links every event from one command
    occurred_at: AwareDatetime
    item: EpicRef | StoryRef | TaskRef   # team, repo, Jira key, task, PR
    from_state: State
    to_state: State
    resume_stack: tuple[State, ...] # where to return to; pausing an open question keeps both
    trigger: Trigger                # command, webhook, timer, agent, system
    command: Command | None         # for example approve, tasks 1-2
    source: Source                  # jira, github, teams, system
    source_message_id: str | None   # the exact comment or message
    invoked_by: UserRef | None      # Entra ID plus linked Jira/GitHub IDs
    performed_by: str               # service account or agent
    decision: PermissionDecision    # allowed or refused, and why
    approved_version: str | None    # fingerprint of the approved plan/design
    workflow_id: str
    run_id: str
    sandbox_id: str | None
    commit_sha: str | None
    attempt: int
```

## Showing that work was picked up
- **Received:** a quick acknowledgement where you asked, aiming for under 5 seconds. GitHub gets an eyes reaction on your comment. Jira has no official API for comment reactions, so it gets a short reply.
- **Working:** one status comment per ticket or PR, edited in place to avoid noise. It shows who asked, the current state, the step, the start time, the last activity and a link to the live view.
- **Jira** also gets the factory state field, so boards and filters can show it. **GitHub** gets a status check on the PR.
- **Still alive:** the runner reports every 30 seconds. After 2 minutes of silence the status says "not responding" and Temporal retries from the saved step.
- **Waiting for you:** the status names the person and the exact reply to write. If the factory is full, it shows "queued" and the position.
- **Refused:** it says why, such as a missing role or an unlinked account.

## Talking to the AI on the code
- **Tag `@ai` on the exact line** or range of lines in the GitHub PR and write normally, such as "@ai why is this not cached?" or "@ai handle an empty list here". No special words are needed.
- **A question** gets an answer in the same thread, pointing to the code. It never changes code.
- **A change** is made by the coding runner on the same branch. It replies in the thread with what it changed and the commit. If it can't tell which you meant, it asks.
- **It continues from where the work is.** It loads the file, line, thread, approved design and saved context, plus the latest branch, including commits people pushed. It never overwrites or rewrites a person's commits.
- **It corrects like a colleague.** It looks for the same mistake elsewhere in the PR, fixes it there too, adds or updates tests, and says so. If it thinks the request is wrong, it explains why and waits for your decision. Locked acceptance tests still need an approved design change.
- **One comment or many.** A single comment starts at once. Comments in a GitHub review are handled together when you submit it. Comments made while it is working are picked up at the next safe point, never by two runs at once.
- **Follow-ups** in the same thread need `@ai` again, so people can talk without triggering it. Only people mark a thread resolved.
- After any change, the checks and CI run again and an earlier approval no longer counts.
- **Same rights as everywhere:** asking needs read access to the repo; changes need write access and the factory role.
- **It learns, with your consent.** A correction can be offered as a rule for the repo. A person accepts it before agents use it.
- GitHub allows line comments only on parts shown in the PR. For other code, name the file in a normal PR comment. After a merge, a change request opens a new PR (22).

## Reopening cancelled work
- `@ai reopen` works on a cancelled epic, story or task at any time, in Jira or Teams, for anyone with the right to approve that kind of work.
- **It first shows what it knows:** who cancelled it and why, how far it got, and what has changed in the code and the ticket since.
- **It must have an answer to each of these before moving on:**
  1. Why is it being reopened, and is the reason it was cancelled resolved?
  2. Is the requirement still the same? If not, what changed?
  3. What should be done differently this time?
  4. Keep the earlier code, or start clean?
  5. Is the approved design still right, given what changed in the code since?
  6. Does anything else depend on it or now block it? For a story or epic: which parts should come back?
- It skips a question only if the ticket already answers it, and shows that answer for you to correct. Vague answers get a follow-up.
- **Then it writes a short summary** of what it will do and where it will continue. Nothing runs until you reply `@ai confirm`.
- **Approvals aren't skipped.** An earlier approval counts only if the story, the design and the code it relies on are unchanged. Otherwise it needs approving again.
- **Within 30 days** it can continue from the saved context. After that the context is gone, so it starts clean from the Jira ticket and any code still on the branch.
- The old PR stays closed. Continued work opens a new PR that links to it.

## Teams, both ways
- A Teams bot built with Microsoft's Teams SDK replaces the one-way webhook. It needs a bot registration and your Teams admin's approval. **Can you get that?** Until then, I'd test against a local fake.
- **To Teams:** questions, approvals, PRs ready for review, failures and finished work, as cards with buttons. One thread per ticket.
- **From Teams:** answer, approve, request changes, stop, resume or ask for status, by button or by mentioning the bot in the thread.
- Teams messages go through the same gateway, commands and permission checks as Jira. The sender's Entra ID is used directly.
- **Jira stays the source of truth.** Each Teams command is first written to the Jira ticket as "Dana, through Teams: approve 1-2", then carried out once. If Jira is down, the command waits and the bot says so.
- Two people pressing the same button is safe: the first counts, and the card then shows who decided.

## 3D views (lightweight)
- **Factory floor:** one production line per repo, with stations for planning, design, coding, checks, review and merge. Each ticket is a box moving between them.
- **Waiting and trouble stand out:** boxes stack up at a gate, so a review backlog is visible. Paused, stuck and failed items differ in shape and label, not only colour.
- **Sandbox bay:** running sandboxes, their age and the 30-minute question countdown.
- **Ticket journey:** click a box to see its path through the state tree and replay it from the log.
- **Company view:** teams as buildings, sized by active work; click to enter one.
- **Plain 2D** for logs, diffs, approvals, permissions and settings, where 3D slows people down. Every 3D view also has a list version.
- **Kept light:** simple shapes and no model files, loaded only when opened, redrawn only on change, fed by the event log. Target: smooth with 1,000 tickets on an ordinary laptop.

## Questions, pauses and restarts (agreed)
- When any agent has a question (state 5), the factory posts it on the Jira ticket and in Teams. You reply in either place.
- The sandbox waits up to 30 minutes. An answer in that time continues in the same sandbox; after that the sandbox is deleted. The task itself stays open for 30 days.
- Context is saved outside the sandbox when the question is asked and after each major step, so a crash loses little: code changes, base commit, agent conversation, test results, image version and the open question.
- A late answer or a restart opens a fresh sandbox from the same image, restores that context and continues. Running processes are not restored, and secrets are stripped before saving.
- Before continuing, it rechecks your access and the approval, brings in newer changes from the main branch, and reruns the tests. A conflict it can't resolve comes back to you as a question.
- Temporal holds the timers and a pointer to the saved context, not the context itself.
- **After an outage,** the factory reads Jira once to catch up on missed `@ai` commands, and skips any it already handled. It never polls otherwise.

## Environments and promotion
- **Local, test and staging** run the same images and the same Helm chart. Only a small settings file differs. Production can be added later as one more settings file.
- **Build once, promote the same image.** Each merge builds signed images. The exact image tested in test is what goes to staging; nothing is rebuilt.
- **Test** updates by itself after a merge. **Staging** needs one click on **Promote**.
- **The Promote screen** shows what runs where, the changes included, test and eval results, and who promoted last. The button stays off, with the reason, until the checks pass.
- **Roll back** is one click to the previous version. Database changes only add fields, so the older version still works.
- **How it works:** the button checks your Entra role, records the action, and commits the new version to Git. Argo CD applies it to the cluster, so Git always shows what should be running.
- **Separate per environment:** database, Temporal namespace, secrets, sandbox area, Jira test project, GitHub test repositories and Teams channel. Test never touches real tickets.
- Tickets in progress finish on the version that started them.

## Easy clusters
- **One command per environment:** `./cluster up local`, `./cluster up test`, `./cluster up staging`, plus `status` and `down`. Running it again is safe. `down` asks first, and keeps the data unless told otherwise.
- **Local:** kind on Podman. **Test and staging:** k3s, a small Kubernetes that runs on ordinary Linux servers, or a managed cluster created with OpenTofu. The chart is the same for both.
- Each command ends with a health check that sends a fake Jira ticket through the whole factory.
- To start light, test and staging can share one cluster in separate namespaces. Moving staging to its own cluster later is a settings change plus a data move.
- **Where should test and staging run:** your own servers, Azure, AWS or Google?

## Sandbox isolation (agreed)
- **No access to anything:** no internet, no internal network, no name lookup, no AI model, no Jira, GitHub, OpenBao or Kubernetes, no credentials, no host files.
- **The AI loop runs outside the sandbox.** It passes in files and commands and reads back the output. The sandbox can't start a connection of its own.
- **Everything needed is in the image beforehand:** tools, packages and test databases, built at onboarding. A new package needs approval and a rebuilt image.
- What comes out is treated as untrusted: only the code changes are taken, then scanned outside before anything is pushed.
- Runs as an ordinary user with a read-only system, limits on processor, memory, processes, disk and time, and is deleted after use.
- A test tries to break out to each of these on every cluster and must fail every time.

## Onboarding a repository
- Any number of teams, each with any number of repos, isolated from each other by Entra group.
- You choose the start and end PR or commit; the default is the last 100 of each. This lets you cut off history from after AI commits began.
- The scan extracts fix patterns and review feedback, each linked to its source. You accept or reject them before agents use them.
- Podman builds the repo's sandbox image and stores it in the registry, pinned by digest.

## Stack (each behind a small interface, so replaceable)
- FastAPI, Pydantic, Temporal, one Postgres, OpenBao, Zot registry, the official Claude SDK for the two planning agents (one call each, no tools), and the same SDK for the coding agent, which gets files and returns changed files, without tools.
- **Models:** two levels only, cheap = Claude Haiku and high = Claude Sonnet, chosen per agent. Opus or anything bigger is never used, also not as a fallback. This covers the coding runner too.
- **Settings:** `.env` for local, OpenBao for test and staging. Jira is reached with the factory's own service account; its token joins these settings when the real Jira is connected.
- **Work is done for a person (agreed):** the factory and its agents may do only what the person who ordered the work may do, although the service account carries it out. This is checked at the command, again when an agent starts, and for every other ticket touched. An agent isn't shown what that person can't see. The coding step must do the same with GitHub: read, push and PR rights are those of the person.
- **A person's Jira rights (agreed):** each person links their Jira account once, and the factory asks Jira as that person. The link can only read. The sign-in is kept in OpenBao, in local too, and the factory's own account gets no administrator rights.
- **How a team works (agreed):** set for a team, and changed for a project (one team with one repository) where needed.
  - Split epics into features first, or directly into stories. Usually directly. Features need a Feature type between Epic and Story in Jira.
  - Split stories into tasks, or start work on the story as a whole. Usually tasks. Without tasks, the label `ai` takes a story from 3 straight to 8 with no design to approve; only an architect can add it with effect. The same holds when it is reopened (33 to 8) or sent back for changes (24 to 8).
- **Cost limit per ticket (agreed):** at most $5 once the high model is involved, for everything spent on that ticket, and $1 if only the cheap model is used. Both can be changed for a team or project. The highest possible cost of a call is set aside before it is made, so the limit can't be passed. At the limit the ticket goes to 29, needs help.
- **Branches (agreed):** every epic or feature has its own branch, `feature/<key>`, and every story has `story/<key>`, started from the branch of its parent and merged back into it. The topmost one is merged into the main branch. A branch is made when an architect starts work on the first story, because that needs write access to the repository, which a product owner may not have.
- **Order of work (agreed):** stories and tasks may need earlier ones. The agent proposes this and a person approves it with the plan.
  - Jira: the order becomes "is blocked by" links, and those links are the only record of it, so people can change it there. An epic or feature also waits for everything in it. A ticket that is closed too early is moved back, with the reason. Cancelled work blocks nothing.
  - GitHub: a required check, `factory/order`, stops a pull request until everything before it is merged, and if it goes into the wrong branch. Admins of a repository can pass it, and GitHub records that.
  - Work on a blocked story can start; only finishing and merging have to wait.
- **Local development (agreed):** hot reload is on unless `--no-reload` is given. The script works on macOS, Linux and Windows through WSL 2.
- Sandboxes are Kubernetes pods with gVisor, which works on this Mac; locally, kind on Podman. They have no network card, because a network policy alone leaves a sandbox open for up to half a second after it starts (measured on 20 December 2026). Every cluster needs a runtime without a network, or nothing runs in a sandbox. Sandboxes hold no credentials: a worker outside pushes the code.
- Inspect AI for evals: story split, task split, and fixes to known past bugs. I'll confirm every licence before adding it.
- Teams uses a two-way bot (see "Teams, both ways").
- React and Three.js for the frontend (see "3D views").
- Helm, Argo CD, k3s and OpenTofu for deployment (see "Environments and promotion").

## Folders
- `contracts/` `decisions/` `rattle/` `gateway/` `security/` `orchestrator/` `agents/` `sandbox/` `registry/` `connectors/` `openbao/` `frontend/` `kubernetes/` `evals/`, and `tests/<same name>/`.
- `contracts/` holds the Pydantic models, including `StateChange` above. Every action is logged with it.

## Keeping it loosely coupled
- **One dependency rule.** Folders import only `contracts/`, never each other. One small startup file per service wires them together. An import check in CI fails the build on a violation.
- **Interfaces named by need, not vendor:** `TicketSource`, `CodeHost`, `ChatChannel`, `SecretStore`, `ImageRegistry`, `SandboxRunner`, `CodingRunner`, `ModelClient`, `PolicyDecider`. Jira, GitHub and Teams fields stay inside their connector.
- **One shared test suite per interface.** The local fake and the real adapter must both pass it, so a replacement is proven by the same tests.
- **Temporal stays at the edge.** Approval and task rules are plain Python with no Temporal imports; workflows only call them.
- **Events for onlookers.** The orchestrator records versioned events in Postgres. Teams, the 3D view and audit read those, so any of them can fail or be removed without stopping a ticket.
- **Each module owns its tables.** No module reads another's; they share IDs and contracts only.
- **Language-neutral contracts.** Pydantic models are published as versioned JSON Schema, and shared example files test the Python and Rattle versions alike.
- **Versioned contracts.** Fields are added, not renamed, so 30-day-old waiting tasks survive an upgrade.
- **Deliberately not doing:** a microservice per folder, or a message broker. Two Python processes (gateway and worker) are enough to start, and the interfaces allow splitting later.

## Proposed additions from research (not agreed yet)
**A. Before it touches a real repository**
- **Webhook inbox.** The gateway saves each Jira event and replies at once; permission checks happen after. Jira stops after five retries, so the agreed catch-up read covers outages.
- **Re-check access at every step,** not only at the start. Someone may change team or leave during a 30-day wait.
- **Approvals tied to an exact version.** If the story, design or task changes after approval, it needs approving again.
- **Tests the coder can't edit.** Acceptance tests come from the approved task in a separate run and are locked. The factory runs them itself and ignores the agent's claim that they passed.
- **Protected files.** Changes to CI workflows, build scripts, permissions or agent rules are blocked or need a named owner. Otherwise a PR could steal CI secrets.
- **Package mirror for image builds.** Sandboxes have no network, so packages are added when the image is built, from a controlled mirror. New packages need approval.
- **Checks before a PR opens:** secrets, vulnerabilities, licences, lint. Onboarding also strips secrets from scanned history.
- **Limits and a stop button.** Cost, time and retry caps per task, at most two CI rounds, and an `@ai stop` plus an admin stop per repo, team or factory.

**B. Before many teams use it**
- **Clarifying questions first.** The requirements agent asks about gaps and hard-to-reverse choices before proposing stories.
- **Independent review** by a fresh agent run, then a named human who owns the PR and can take over the branch.
- **Review capacity.** Cap open AI PRs per repo, run tasks touching the same files one after another, and remind reviewers in Teams.
- **Trust levels per repo:** suggest only, then draft PRs, then normal PRs. A repo moves up on results.
- **Scorecard.** Merge rate, rework, reverts, escaped bugs, review wait and cost per merged PR, compared with human PRs.
- **Operations.** OpenTelemetry traces, alerts, tested backups of Postgres and OpenBao, and Temporal worker versioning so waiting tasks survive releases.
- **Evidence.** Tamper-evident audit log, signed commits and images, a software bill of materials, and a record of model, prompt version and approver per PR.
- **Data rules per repo:** which models may see the code, where it is processed, how long it is kept, and who may see results in Jira and Teams. **Agreed: ticket text may be sent to Claude. Still open: source code, which the coding step needs.**

**C. Later:** learning from repeated review comments, preview environments per PR, Entra Agent ID, scheduled maintenance tasks.

**Not proposed:** automatic merging, automatic production deploys, more planning agents, a second region.

## Build order, each step tested before the next
1. Contracts, decision rules in Python with shared test examples, a signed fake Jira webhook driving a real Temporal workflow, and `./cluster up local`.
2. The approved state tree, both agents, approvals, partial task approval, 30-day restart.
3. Onboarding scan, image build, sandboxed fix through to a PR. gVisor is tested on this Mac and in use.
4. 3D frontend, two-way Teams bot, test and staging with the Promote screen, evals.
5. The move to Rattle runs alongside, in the order under "Moving to Rattle". It comes before large new Python features.
6. Your real Entra, Jira, GitHub and Teams. Until you provide access, these run against local fakes, and I'll say so.
