<div align="center">

# 🏭 Rattle Factory

### Label a Jira ticket `ai`. Get a tested pull request. Stay the boss.

[![Checks](../../actions/workflows/checks.yml/badge.svg?branch=main)](../../actions/workflows/checks.yml)
[![Clean machine](../../actions/workflows/clean-machine.yml/badge.svg?branch=main)](../../actions/workflows/clean-machine.yml)
[![Rattle: proven permission rules](https://img.shields.io/badge/Rattle-proven_permission_rules-f7768e)](rattle/permissions/src/main.rt)
[![MIT licence](https://img.shields.io/badge/licence-MIT-bb9af7)](LICENSE)
![Python 3.15](https://img.shields.io/badge/Python-3.15-3776AB?logo=python&logoColor=white)
![Runs on your laptop](https://img.shields.io/badge/runs_on-your_laptop-9ece6a)

<img src="docs/images/3d-view.webp" alt="The factory floor in 3D: tickets travel from the Jira inbox through planning, coding, a rule check, the sandboxes and two locks to the pull requests" width="100%">

<sub>Recorded from the 3D demo in this repo. Its tickets are made up, and it isn't wired to the live factory yet.</sub>

[**Fly around it**](#-fly-around-the-factory) · [**Run it**](#-run-it) · [**How it works**](#-how-it-works) · [**What's real**](#-whats-real-and-whats-not) · [**Guide**](docs/guide.md)

</div>

---

AI agents are great at writing code and terrible at knowing when to stop. So this factory gives them a
conveyor belt, a locked room and a human with a stop button.

- 🧮 **Has permission rules that are proven, not just tested.** They're written in
  [Rattle](https://github.com/anthropics/rattle), a brand-new language whose compiler checks proofs, and again in
  Python. Both must say yes, or nothing happens.
- 🎫 **Lives in your tickets.** Talk to it with `@ai` comments. No new app to learn.
- 🙋 **Asks before it guesses.** Vague ticket? It asks questions first, then goes on with your answers.
- 🔒 **Locks AI code in a box.** Tests run in a throwaway sandbox with no network, no keys and its own kernel.
- 🔑 **Has no superpowers.** It can only do what the person who ordered the work may do.
- 💸 **Has a spending limit.** $5 a ticket by default, $1 with the cheap model. Our demo ticket cost about $0.05.
- 🧑‍⚖️ **Never merges.** People review. People merge. Always.

## 🕹️ Fly around the factory

Just want the pretty part? You need Node.js, and nothing else:

```sh
git clone https://github.com/sis-factory/rattle-factory.git
cd rattle-factory/3d-view
npm ci && npm run dev
```

Open <http://localhost:5173>. Drag to orbit, click a robot to read its log, and answer the ones with a **?**.

| Zoom in on the locked sandboxes | Help a robot that got stuck |
|:---:|:---:|
| <img src="docs/images/3d-sandboxes.webp" alt="Close-up of the 3D floor: robots in the glowing sandbox block, with a dashed line from a stuck one back to Jira"> | <img src="docs/images/3d-question.webp" alt="A robot's panel: its steps, spend and log, and the question it asks a person"> |

## 🚀 Run it

The whole factory, on your own Mac or Linux computer. **No API key, no Jira, no GitHub account:** stand-ins play those parts.

```sh
git clone https://github.com/sis-factory/rattle-factory.git
cd rattle-factory
./cluster up local        # on Linux: sudo ./cluster up local
```

This builds a small Kubernetes cluster, tries to break out of its own sandboxes, checks the permission rules,
and takes one demo ticket all the way to a merged pull request. Then:

```sh
./cluster open local    # watch the workflows
./cluster down local    # stop; your data is kept
```

**Want real AI?** Copy `.env.example` to `.env`, add your `ANTHROPIC_API_KEY`, and run `up` again. It uses Claude
Haiku and Sonnet. This costs a few cents each time.

<details>
<summary><b>What you need, and where it was tested</b></summary>

<br>

`podman`, `kind`, `kubectl`, `helm`, `openssl`, `curl` and `bzip2`. On a Mac with Homebrew, the script offers to
install what's missing. On Windows, use WSL 2 and keep the project inside WSL, not under `/mnt/c`.
On Linux and WSL, put `sudo` before every `./cluster` command: only the administrator may set the sandboxes' limits.

| Computer | Tested? |
|---|---|
| Mac with Apple chip | ✅ Yes, with real Claude and with the stand-ins |
| Linux (Ubuntu 24.04, Intel/AMD and ARM) | ✅ On every change, on empty machines at GitHub, with the stand-ins |
| Windows with WSL 2 | ❔ Never tested |
| Mac with Intel chip | ❔ Never tested |

</details>

## 🧠 How it works

```mermaid
flowchart LR
    J["🎫 Jira ticket<br/>label: ai"] --> D["📐 AI drafts<br/>a design"]
    D -- "has questions" --> Q["🙋 You answer"]
    Q --> D
    D --> A{"🧑‍⚖️ You approve?"}
    A -- "changes" --> D
    A -- "yes" --> C["🤖 AI writes<br/>one small change"]
    C --> R["🚧 Rule check<br/>no keys, no edited tests"]
    R --> S["🔒 Sandbox<br/>runs the tests"]
    S -- "failed: one more try" --> C
    S -- "passed" --> L["🔑 Two locks<br/>Python + Rattle"]
    L --> P["🔀 Pull request"]
    P --> M["🧑‍💻 You review<br/>and merge"]
```

You steer it from the ticket:

| You write | It does |
|---|---|
| `@ai approve 1-2` | Builds tasks 1 and 2, and leaves the rest |
| `@ai changes use cents, not floats` | Goes back and fixes the design |
| `@ai stop` / `@ai resume` | Takes a break, then goes on |
| `@ai cancel` | Stops. You can reopen it later |

Laptop died halfway? The work is saved and goes on where it stopped.

## 🛡️ The nerdy security bit

- **The sandbox is boring on purpose.** [gVisor](https://gvisor.dev) gives it a kernel of its own and no network
  card. The runner looks for one anyway, and refuses to work if it finds it. The AI itself runs outside.
- **The AI has no tools.** It gets files and returns files. It can't run commands.
- **It can't cheat on tests.** A change that edits existing tests, or contains something that looks like a key, never runs.
- **The proof gets proven again.** GitHub rebuilds it from scratch on every change, then compares Rattle with
  Python in all **18,063,360** cases. We also planted bugs on purpose, and the proof refused them.

> [!NOTE]
> "Proven" covers the permission rules and nothing else. Passing questions to them and reading the answers is
> tested, not proven. Rattle is a research preview that its makers don't recommend for production.

## 🧪 What's real and what's not

This is early. It's fun to play with and **not ready for production**.

| ✅ Works today | 🎭 Stand-in for now | 🔜 Not built yet |
|---|---|---|
| Planning, questions, approvals | Jira: the real connector is written, but has never talked to the real Jira | 3D view of the live factory |
| Coding in a locked sandbox | GitHub: same story | Teams bot |
| Pull requests in the right order | Sign-in: people and roles come from a file | Promote screen for test and staging |
| Permissions checked twice | AI: sample agents, until you add a key | Fixes after a code review |
| Spending limits, full audit log | | Several tasks at once, languages other than Python |

## 🤝 Come break it

- 🐛 Found a way out of the sandbox, or past the locks? That's the best kind of
  [issue](../../issues).
- 🎨 Into Three.js? Wiring the [3D view](3d-view) to the live factory is wide open.
- 📖 Curious? Start with the [guide](docs/guide.md), then the [plan with all 34 states](docs/plan.md).
- ⭐ Like where it's going? A star helps other people find it.

Not affiliated with Anthropic, who make Rattle and Claude.

**Licence:** [MIT](LICENSE). The 3D view comes from an earlier project with [its own MIT notice](3d-view/LICENSE), and
the built Rattle program contains parts of Rattle, under [their licence](rattle/built/LICENSE).
