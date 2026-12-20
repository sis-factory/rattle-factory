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
- One approved task at a time becomes a pull request: an agent writes the change, the project's tests
  run in a sandbox that can reach nothing, and a person reviews and merges it.
- After an outage, one read of Jira for commands that were missed. Each is handled once.
- People link their Jira account once, and the factory asks Jira as them what they may do.
- Rules for each team and project: epics into features or not, stories into tasks or not, and the most
  a ticket may cost.
- An add-only log of every change and every refusal.
- A local Kubernetes cluster, with a sandbox area that can reach nothing.

## What is a stand-in

- **The AI agents, until you add a key.** `connectors/sample_planner.py` returns the same sample text
  each time, and `connectors/sample_coder.py` adds the same small piece of code. The real ones are in
  `connectors/claude_planner.py` and `connectors/claude_coder.py`.
- **Jira.** `apps/fake_jira.py` imitates the parts of Jira Cloud we use. `connectors/jira.py` is
  written for the real API but has never spoken to it.
- **GitHub.** `apps/fake_github.py` imitates it. `connectors/github.py` has never spoken to the real one.
- **Entra.** People and roles come from a file.

## Not built yet

Onboarding, Teams, the 3D view and the Promote screen. Of the coding step: questions from the coding
agent, `@ai` on lines of code, corrections after a review, several tasks at once, work on a whole story
without tasks, the check of a finished story, checks by GitHub itself, and an image for each repository.

## Rattle

Rattle, a language whose compiler checks proofs, becomes the factory's main language, one part at a
time. Its makers call it an unmaintained research preview that isn't for production; that risk is
accepted. A Python part stays until its Rattle version passes the same tests. The browser UI stays in
TypeScript, and Postgres, OpenBao, Kubernetes and Podman stay. The order is in `docs/plan.md`.

So far one part exists: `rattle/permissions`, which is `decisions/permissions.py` written again and
proven. **An action needs a yes from both.** If they disagree, or the Rattle program doesn't answer, the
action is refused and the ticket says so. The program runs as a child of the worker and has no network
address. Its answers matched Python's in all 18,063,360 compared cases.

- The rules in readable form are in `rattle/permissions/specs/Lib.antt`.
- Not proven, only tested: reading the question, writing the answer, and `decisions/two_checks.py`, which
  puts Python's values into the question. The comparison goes through all of these.
- `rattle/built/` holds the finished program, because building it takes the Rattle compiler. It is made
  for x86-64; on ARM computers such as Apple Macs, the emulator of Podman's Linux machine runs it.
- After a change to `decisions/permissions.py`, or to the roles, states or events it uses, change the
  Rattle version too. `./cluster prove --store` proves it again and stores the new program. It needs 16 GB
  of memory for Podman, and an x86-64 processor or an emulator.
- `.github/workflows/checks.yml` runs the proof, the comparison with Python and all tests on every change.

## Run it

```sh
./cluster up local      # create or update everything, then test it
./cluster check local   # sandboxes, permission rules, and one ticket through the factory
./cluster open local    # Temporal's own screen
./cluster jira local    # what the Jira login in .env may do; it only reads
./cluster down local    # stop; the data is kept
```

Locally, saving a Python file restarts the programs that use it within a few seconds. Run `up` again
after changing packages, `.env` or anything in `kubernetes/`. `./cluster up local --no-reload` runs the
built image, as test and staging do.

To try it as a person, run `./cluster open local` and link a made-up account at
<http://localhost:8090/link>.

Needs `podman`, `kind`, `kubectl`, `helm`, `openssl`, `curl` and `bzip2`. On a Mac with Homebrew, missing ones
are installed after asking.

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
chosen. Without a Claude key the sample agents are used. With one, ticket text is sent to Claude, and
source code only where a team allows it (see "How code is written"). `CODER_MODEL` sets the coding
agent's model in the same way.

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

## How code is written

1. An architect approves tasks. One starts as soon as everything it needs is merged.
2. The agent gets the task, the design and the files of the story's branch, and returns changed files. It
   works outside the sandbox and has no tools.
3. `decisions/coding.py` refuses a change that edits existing tests or how they run, contains something
   like a key, or is too large. Such a change never runs.
4. The project's tests run in a new sandbox, which is then deleted. Only the result and the last lines of
   output come back. gVisor gives each sandbox a kernel of its own and no network card. If a sandbox does
   have a network, nothing runs in it. `./cluster up` installs a fixed version of gVisor and checks the
   download.
5. If that fails, the agent gets one more try. After that a person is asked.
6. The change becomes the branch `task/<story>-<number>` and a pull request into the story's branch. This
   needs the write access of the person who ordered the work.

Source code is sent to Claude only where `code_to_claude: true` is set for the team or project. The
usual value is false; only the made-up demo shop has it on. A repository may have at most 300 files and
300 KB for now, and tests run with Python and pytest only (`sandbox/Containerfile`).

With a Claude key in `.env`, `./cluster up local` and `./cluster check local` use the real agents, which
costs money each time. One run cost $0.05.

## Branches and order

`feature/<key>` for an epic or feature, `story/<key>` for a story, and `task/<key>-<number>` for a task,
each merged into the branch above it.
Which ticket waits for which is read from the "is blocked by" links in Jira; change them there.

The factory sets a ruleset called `software-factory` on each repository: the main branch and all
`feature/` and `story/` branches need a pull request with one approval and the check `factory/order`. This applies to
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
- `sandbox/` the image in which AI-written code is tested
- `rattle/` the permission rules in Rattle, proven, and asked together with the Python ones
- `kubernetes/` the Helm chart and settings for each environment
- `tests/` one folder for each of the above
