# Software factory

Jira tickets in, reviewed pull requests out, with people approving every step.
The full plan is in [docs/plan.md](docs/plan.md).

## What works today

- All 34 states of the approved diagram, and every allowed move, in `contracts/states.py`.
- Permission, command, approval and next-state rules in `decisions/`.
- Work done for a person: the service account carries it out, but only what that person may do
  themselves. Checked at every command, when an agent starts, and for other tickets it touches.
- Signed Jira webhooks, saved before they are acknowledged, then handed to Temporal.
- Epics: start, plan, approve, stories created. Stories: `ai` label, design, approve all or some
  tasks, send back to the epic, pause, resume, cancel, expire after 30 days.
- Agents that ask questions first, and go on with the answer. After three rounds they must propose
  and state what they assumed.
- Reopening cancelled work: fixed questions, follow-ups while answers are vague, then a summary that
  a person confirms. Within 30 days it goes on from the kept context; after that it starts clean.
- A branch for every epic, feature and story, and an order that is enforced: Jira tickets closed too
  early are moved back, and GitHub merges only what is next.
- After an outage, one read of Jira for commands that were missed. Each is handled once.
- People link their Jira account once, and the factory asks Jira as them what they may do.
- Rules for each team and project: epics into features or not, stories into tasks or not, and the most
  a ticket may cost.
- An add-only log of every change and every refusal.
- A local Kubernetes cluster, with a sandbox area that can reach nothing.

## What is a stand-in

- **The AI agents, until you add a key.** `connectors/sample_planner.py` returns the same sample text
  each time. The real ones are in `connectors/claude_planner.py` (see below).
- **Jira.** `apps/fake_jira.py` imitates the parts of Jira Cloud we use. `connectors/jira.py` is
  written for the real API but has never spoken to it.
- **GitHub.** `apps/fake_github.py` imitates it. `connectors/github.py` has never spoken to the real one.
- **Entra.** People and roles come from a file.

## Not built yet

Coding, opening pull requests, onboarding, Teams, the 3D view and the Promote screen.

## Rattle

Rattle, a language whose compiler checks proofs, becomes the factory's main language, one part at a
time. Its makers call it an unmaintained research preview that isn't for production; that risk is
accepted. A Python part stays until its Rattle version passes the same tests. The browser UI stays in
TypeScript, and Postgres, OpenBao, Kubernetes and Podman stay. The order is in `docs/plan.md`.

So far only `rattle/permissions` exists: `decisions/permissions.py` written again and proven. Its
answers matched Python's in all 18,063,360 compared cases. It is **not connected yet**: Python still
decides alone.

- The rules in readable form are in `rattle/permissions/specs/Lib.antt`.
- Not proven: printing the table of answers, and turning Python's values into Rattle's.
- After a change to `decisions/permissions.py`, or to the roles, states or events it uses, change the
  Rattle version too, prove it again and rerun `rattle/compare_with_python.py`.

## Run it

```sh
./cluster up local      # create or update everything, then test it
./cluster check local   # sandbox isolation, and one ticket through the factory
./cluster open local    # Temporal's own screen
./cluster down local    # stop; the data is kept
```

Locally, saving a Python file restarts the programs that use it within a few seconds. Run `up` again
after changing packages, `.env` or anything in `kubernetes/`. `./cluster up local --no-reload` runs the
built image, as test and staging do.

To try it as a person, run `./cluster open local` and link a made-up account at
<http://localhost:8090/link>.

Needs `podman`, `kind`, `kubectl`, `helm` and `openssl`.

**Windows:** use WSL 2, with the project in a folder inside WSL such as `~/software-factory`, not under
`/mnt/c`. Install the tools inside WSL. If systemd is off, the script says how to turn it on.

`test` and `staging` work the same way. For now each is a separate cluster on this computer, with the
fake Jira.

## Settings

Locally they are in the file `.env` (see `.env.example`); run `./cluster up local` after a change.
Test and staging keep them in OpenBao:

```sh
./cluster set test ANTHROPIC_API_KEY      # asks for the value and doesn't show it
./cluster set staging ARCHITECT_MODEL     # cheap or high
```

There are two model levels: `cheap` is Claude Haiku and `high` is Claude Sonnet. Nothing bigger can be
chosen. Without a Claude key the sample agents are used. With one, ticket text is sent to Claude and
source code isn't; `./cluster check` then uses the real agents too, which costs a little each time.

Passwords that the clusters make up for themselves (Postgres, the fake Jira) and OpenBao's unseal key
are Kubernetes secrets, not in OpenBao.

## How each team works

Set this under `teams` in `kubernetes/environments/demo.yaml`, then run `./cluster up`. A project, which
is one team with one repository, can differ through its own `rules`.

- `epics_into_features` (false): split an epic into features first, then each feature into stories.
  Jira needs a Feature type between Epic and Story for this.
- `stories_into_tasks` (true): if false, the label `ai` starts work on the whole story at once, with no
  design to approve. Only an architect can start it.
- `max_cost_high` (5) and `max_cost_cheap` (1): US dollars for one ticket in total. The first holds once
  the high model is involved, the second if only the cheap one is used. It is worked out from Claude's
  list prices, which are in `connectors/claude_planner.py`.

## Branches and order

`feature/<key>` for an epic or feature, `story/<key>` for a story, each merged into the branch above it.
Which ticket waits for which is read from the "is blocked by" links in Jira; change them there.

The factory sets a ruleset called `software-factory` on each repository: the main branch and all
`feature/` branches need a pull request with one approval and the check `factory/order`. This applies to
everyone's pull requests, also those that have nothing to do with the factory. They pass at once, but
wait while the factory is down. Repository admins can merge regardless.

## After an outage

The factory notices when it was down for more than a minute and reads Jira once. If Jira couldn't reach
it although it was running, have it read the last hours: `./cluster catch-up test 3`.

## Test it

```sh
uv run pytest
uv run ruff check . && uv run mypy && uv run lint-imports
```

Tests of the Postgres parts run when `FACTORY_TEST_DATABASE_URL` is set, and are skipped otherwise.

## Folders

Every folder may use `contracts/` and `decisions/`. Only `apps/` connects the others.

- `contracts/` states, records and interfaces, also published as JSON Schema
- `decisions/` the rules, with example files that the Rattle version must also pass
- `gateway/` receives webhooks
- `security/` signature checks, OpenBao, and the page for linking a Jira account
- `orchestrator/` the Temporal workflow and the log
- `connectors/` Jira, GitHub, the Claude agents, and the stand-ins for Entra and the agents
- `apps/` the programs that run
- `rattle/` the permission rules in Rattle, proven but not connected
- `kubernetes/` the Helm chart and settings for each environment
- `tests/` one folder for each of the above
