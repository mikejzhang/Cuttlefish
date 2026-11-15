# Cuttlefish: Plan for v1

*November 2026. Current milestone: **1. Foundations**.*

This is the build plan for v1 as defined in [SPEC.md](SPEC.md), following [ARCHITECTURE.md](ARCHITECTURE.md). It is a **living document**, planned in rolling waves: the current milestone is described in detail; later milestones are outlines that get their detail when they become current.

## How work is organised

```
v1
└── Milestone          one after another; each ends with something working and demonstrable
    └── Work package   run in parallel within the milestone; one Claude Code session each
        └── Task       the checklist inside a work package; sets the order and the pull requests
```

| Level | What it is | Where it lives | Example |
| --- | --- | --- | --- |
| **Milestone** | A step that ends with something **working and tested** that can be demonstrated. The next milestone starts when this one is done. | This file, and a **GitHub milestone** grouping its issues | 2. Agent offline and portal |
| **Work package** | A coherent feature with a clear goal and hours of work, owning its own part of the code. One session builds it from start to finish. The packages of a milestone run **in parallel**. | A **GitHub Issue** written from the [work package template](../.github/ISSUE_TEMPLATE/work-package.md) | Sandbox |
| **Task** | A step inside a work package. Tasks set the order of work and mark where to open a pull request (⇒). They are not handed to separate sessions. | The checklist in the issue | 1.5 Core schema and `transition()` |

**Why this shape:**
- **Size work for sessions, not for people.** Writing code is cheap for a session. What costs time is starting and briefing a session, and the owner reviewing and merging. So work packages are large, and parallel work is split by independent areas of the code rather than by cutting one area into small pieces.
- **Milestones in order keep the plan easy to follow.** Within a milestone, the work packages don't depend on each other's unfinished work, only on earlier milestones. If one package finishes early, its session may start on the next milestone's work, but that is the exception.
- **No epics.** A GitHub milestone already groups a milestone's issues and shows its progress, so a separate parent issue would only repeat it. If a work package ever grows too large for one session, it is split into sub-issues.

### Running a work package

1. **Before starting, the milestone is planned** with `/plan-milestone N` (`.claude/skills/plan-milestone/`), in a fresh session started from an up-to-date `main`. The session splits the milestone into work packages, agrees the interfaces between them, and shows the owner the plan. The PLAN.md changes go through a pull request; once it has merged, the session creates the GitHub milestone and one issue per work package from the [template](../.github/ISSUE_TEMPLATE/work-package.md). Issues come last, so they never point at an unmerged plan, and new worktrees branch from a `main` that already has it.
2. **Start a session in its own worktree** and point it at the issue:
   ```bash
   git -C ~/Projects/Cuttlefish fetch
   git -C ~/Projects/Cuttlefish worktree add ../Cuttlefish-sandbox -b feat/m2-sandbox origin/main
   cd ~/Projects/Cuttlefish-sandbox && claude
   > Work on issue #N. Read it and the docs it lists, show me your plan, then wait.
   ```
   CLAUDE.md loads automatically; the session reads the issue with `gh issue view N`. Each worktree needs its own install (`uv sync`, later `pnpm install`), because ignored folders such as `.venv` aren't shared. When a pull request merges on GitHub, `git fetch` (from any folder) and `git rebase origin/main` bring it into a worktree that needs it.
3. **The session works through the checklist,** ticking tasks off on the issue. At each ⇒ it opens a pull request from its own branch (`feat/m1-setup`, `feat/m1-lifecycle`), marked `Part of #N`; the last says `Closes #N`. CI must pass and the owner reviews each one. If the previous pull request hasn't merged yet, the session branches from it and keeps working.
4. **Staying in scope:** a session changes only what its issue lists under *Owns*. Shared files are the exception: `pyproject.toml` and `uv.lock` (add only what you need; on conflict, rebase and re-run `uv lock`), and the Commands section of CLAUDE.md (add only your own commands). Changing anything else, or an agreed interface, needs the owner's agreement first.
5. **When a milestone ends:** the owner runs `/plan-milestone` for the next one (step 1). Planning can start while the last pull request of the current milestone is still open, once the interfaces it builds on have merged. Finished worktrees are removed with `git worktree remove`.

## Milestones

| # | Milestone | Work packages, in parallel | Ends with | Status |
| --- | --- | --- | --- | --- |
| 1 | **Foundations** | Core foundations · Stand-in phase 1 | The lifecycle and queue are fully tested; the stand-in passes every contract command offline | **Current** |
| 2 | Agent offline and portal | Harness · Sandbox · Portal · Stand-in phase 2 | A scripted fake model "fixes" a planted bug in a real sandbox; a report can be submitted and followed in the portal | Outline |
| 3 | First real fix, measured | Agent with the real model · Evaluation · Portal on real runs | A planted bug fixed for real; `cuttlefish-eval --tier smoke` writes a report | Outline |
| 4 | Previews, approval and pull requests | Previews · Approval · GitHub | A ticket goes from report to a merged pull request | Outline |
| 5 | Ready for the beta | Network · Safety · Operations | Deployed and safe for real users | Outline |
| 6 | Real target app and full evaluation | Real target app · Planted bugs and referee tests, then the full eval and the beta | Spec 13.2 met | Outline |

**Why this order:**
- **Riskiest first.** The biggest unknown is whether the agent can reliably fix bugs. Milestones 2–3 build a thin version of the whole loop (a *walking skeleton*) before previews, pull requests and hardening are built around it.
- **Measure early.** The evaluation harness is built in milestone 3, alongside the first real fix, so every later change to the agent can be measured, not guessed.
- **Parallel where the code allows.** The portal only needs milestone 1, so it is built in milestone 2 alongside the harness. Milestone 1 has only one Cuttlefish package because its parts form a chain (database → rules → `transition()` → queue).

## Current milestone: 1. Foundations

### Goal

The core everything else builds on: a Python project with its tooling and CI, a Postgres database managed by migrations, and the ticket lifecycle from spec section 8 as tested code, including the queue. No model calls, no Docker sandboxes, no UI. Alongside, the stand-in becomes an app Cuttlefish can run.

### Done when

- [ ] A fresh clone can install, lint, type-check and run the tests with the commands in CLAUDE.md, and CI runs them on every pull request.
- [ ] Postgres runs locally with one command, and migrations build the schema from an empty database.
- [ ] Every transition in spec section 8 is allowed by code, and every other transition is refused, each with a test.
- [ ] `transition()` records the state change, its history row and its timeline event in one database transaction.
- [ ] The queue hands out tickets one at a time, first in first out, never the same ticket twice, and not while paused.
- [ ] Scenario tests drive tickets through the main paths of the spec (task 1.7).
- [ ] The stand-in meets its phase 1 "done when" (its `docs/BRIEF.md`, section 3).

### Work packages

| Package | Repository | Owns |
| --- | --- | --- |
| **Core foundations** | Cuttlefish | `cuttlefish/` (the whole Python project), `deploy/compose.dev.yml`, `.github/workflows/` |
| **Stand-in phase 1** | cuttlefish-standin | The stand-in repository; its brief is `docs/BRIEF.md` there. **Done** ([stand-in #3](https://github.com/mikejzhang/cuttlefish-standin/issues/3)). |

Stand-in phase 2, a milestone 2 package, started early, during milestone 1, because it needs nothing from Cuttlefish ([stand-in #6](https://github.com/mikejzhang/cuttlefish-standin/issues/6)).

### Core foundations: module layout

```
cuttlefish/                     Python project root (pyproject.toml, uv.lock)
  src/cuttlefish/
    config.py                   settings
    db/                         engine, sessions, models, Alembic migrations
    lifecycle/
      states.py                 State enum, Actor enum
      rules.py                  transition table and checks, pure logic
      transitions.py            transition(): rules + database
      queue.py                  claim_next() and enqueue
    request_types/              request-type configuration and intake validation
  tests/
deploy/compose.dev.yml          local Postgres
```

### Core foundations: tasks

**1.1 Project setup.** Create the Python project under `cuttlefish/` with uv; configure ruff, pyright (strict) and pytest; add pre-commit hooks for the fast checks; add a GitHub Actions workflow running lint, type check and tests. Fill in the Commands section of CLAUDE.md. *Done when* a trivial test passes locally and in CI.

**1.2 Database layer.** Docker Compose file for a local Postgres; settings loaded from the environment (pydantic-settings); SQLAlchemy async engine and session handling; Alembic initialised and wired to the models' metadata, with LangGraph's future checkpoint tables excluded from autogeneration; a pytest fixture that creates a fresh test database and applies migrations. *Done when* an empty first migration applies and a test can open a session against the test database.

⇒ **Pull request 1: project setup and database layer.**

**1.3 Lifecycle rules.** Pure logic, no database. The `State` enum (every state in spec section 8, including *Queued* and *Re-verifying*), the `Actor` enum (system, requester, owner), and the transition table: which moves are allowed, by whom, and under which conditions (for example *Needs more info* is final once the resubmission limit is reached; *Failed* only via attempt or spend limits). A function that checks a proposed move against a snapshot of the ticket and raises a clear error if it isn't allowed. *Done when* every allowed move and a broad set of forbidden ones are tested, and the table can be read side by side with spec section 8.

**1.4 Request types and intake validation.** The configuration format for request types (v1: `bug`, with the fields in spec 7.1 and its triage rules text), loaded from versioned files and validated with Pydantic. A function that validates a submission against its type, returning an error naming each missing required field. *Done when* the `bug` type loads, valid and invalid submissions are tested, and a second dummy type can be added in a test without changing any code (spec section 10, *Ready for features*).

**1.5 Core schema and `transition()`.** SQLAlchemy models and the first real migration for `tickets`, `ticket_transitions`, `timeline_events`, `model_calls` and `settings` (ARCHITECTURE.md section 7; other tables come with later milestones). `transition(ticket, to_state, reason, actor)` checks the move with the 1.3 rules, then updates the ticket and inserts the history row and timeline event in one transaction. *Done when* a refused move changes nothing, an accepted one writes all three rows, and a failure part-way leaves no partial change.

**1.6 The queue.** Entering *Queued* records the stage the ticket waits for and when it joined. `claim_next()` takes the oldest queued ticket with `SELECT … FOR UPDATE SKIP LOCKED`, moves it into its stage through `transition()`, refuses while the pause flag is set, and refuses while another ticket holds the agent (spec 7.4). *Done when* tests show first-in-first-out order, a rejected ticket going to the back, two concurrent claims never getting the same ticket, and nothing claimed while paused.

⇒ **Pull request 2: lifecycle rules, request types, `transition()` and the queue.**

**1.7 Lifecycle scenario tests.** Tests that drive tickets through the spec's flows using only lifecycle functions (no agent): the happy path to *Merged*; rejections up to *Rejected (final)*; an "anything else" rejection that doesn't count; resubmission up to the *Needs more info* limit; *Needs owner* sent back; *Failed* retried; cancellation; expiry to *Expired, no response*. *Done when* each flow passes and any gap found in the rules is fixed or raised as a spec question.

⇒ **Pull request 3: scenario tests.** Closes the issue.

## Later milestones (outlines)

Each outline names its work packages. Their owned code and the interfaces between them are settled when the milestone becomes current.

### 2. Agent offline and portal
- **Harness:** the model gateway (budget check, call, spend record, trace span) with a scripted fake model; the `model ⇄ tools` loop as a LangGraph subgraph; `specify_graph` and `implement_graph` with the Postgres checkpointer; resume after a crash.
- **Sandbox:** sandbox containers built from the stand-in's `.cuttlefish.yml`, running its commands with no network and read-only protected paths; the harness tools; the diff check; commit-per-step working copies.
- **Portal:** FastAPI endpoints, the React portal (ticket list, ticket page, timeline), the Report-a-bug button, login through a signed token, redaction at intake.
- **Stand-in phase 2:** features 3–7 (stand-in repository). Started early, during milestone 1: [stand-in #6](https://github.com/mikejzhang/cuttlefish-standin/issues/6).

*Ends with* a scripted fake model "fixing" a planted bug in the stand-in inside a real sandbox, a killed worker resuming from its last step, and a report submitted through the button and followed in the portal.

*For planning:* this is the first milestone with several Cuttlefish sessions at once. Local Postgres (and any other service) must take its port, database name and Compose project name from settings, so two worktrees can run side by side.

### 3. First real fix, measured
- **Agent:** a command-line entry point that runs triage, specify, implement and verify with the real model; prompts for each stage; tool output limits.
- **Evaluation:** the harness with the pin file, planted-bug format, referee and hidden regression tests, the control, scoring and the report; built against fake runs first.
- **Portal on real runs:** the live timeline over server-sent events, and the owner controls (pause, retry, cancel, send back).

*Ends with* at least one planted bug fixed for real, with its spend recorded and its trace viewable in Jaeger, and `cuttlefish-eval --tier smoke` producing a report for about 5 bugs.

### 4. Previews, approval and pull requests
- **Previews:** preview containers, Traefik routing and forward auth, expiry and the limit of 3.
- **Approval:** approve and reject, comment classification, re-verify after approval. The API checks the approval mode (7.7) before calling `transition()`: the lifecycle lets both requester and owner decide from *Preview ready*, whatever the mode.
- **GitHub:** the GitHub App, the repository mirror, pull requests and webhooks.

*Ends with* a ticket going from report to a merged pull request.

### 5. Ready for the beta
- **Network:** the egress proxy and network rules.
- **Safety:** planted injection reports, redaction checks.
- **Operations:** remaining owner controls and timers, tracing everywhere, deployment to a server with backups. The approval timeout fires only in the default approval mode (7.7); the lifecycle allows *Preview ready → Expired, no response* in any mode, so the timer job makes that check.

*Ends with* Cuttlefish deployed and safe for real users.

### 6. Real target app and full evaluation
- **Real target app** (its own repository).
- **Planted bugs and referee tests:** 20+ bugs that slip past its suite, with referee and hidden regression tests.
- Then the full evaluation and the two-week beta (spec 13.2).
