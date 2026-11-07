# Cuttlefish: Plan for v1

*November 2026. Current milestone: **1. Foundations**.*

This is the build plan for v1 as defined in [SPEC.md](SPEC.md), following [ARCHITECTURE.md](ARCHITECTURE.md). It is a **living document**, planned in rolling waves: the current milestone is broken into tasks; later milestones are outlines that get their tasks when they become current.

## How this plan works

- **Version → milestones → tasks.** v1 is split into milestones. Each milestone ends with something **working and tested** that can be demonstrated. Each task is one session's work and one pull request.
- **Tasks live in GitHub Issues.** This file holds the milestones, their order and the reasoning. Each task of the current milestone is a GitHub Issue with a self-contained description, grouped under a GitHub milestone. A session is told "work on issue #N".
- **One task, one branch, one pull request.** The branch is named after the task (`feat/1.3-lifecycle-rules`), the pull request says `Closes #N`, and CI must pass.
- **Parallel tasks run in separate git worktrees**, one session each (see [Running tasks in parallel](#running-tasks-in-parallel)).
- **When a milestone ends:** its section here shrinks to a short summary with anything learned, the next milestone is broken into tasks, and its issues are created.

## Milestones

| # | Milestone | Ends with | Needs | Status |
| --- | --- | --- | --- | --- |
| 1 | **Foundations** | Python project, Postgres and migrations, the ticket lifecycle and queue, fully tested | — | **Current** |
| 2 | Agent harness, offline | Model gateway with a fake model, LangGraph stages, sandbox tools working on the stand-in | 1, stand-in phase 1 | Outline |
| 3 | First real fix end to end | A planted bug in the stand-in is fixed from the command line with the real model: specify, implement, verify | 2 | Outline |
| 4 | Smoke evaluation | `cuttlefish-eval --tier smoke` runs about 5 planted bugs and the control, and writes a report | 3 | Outline |
| 5 | Portal and intake | API, portal, Report-a-bug button, login, live timeline | 1 (can start alongside 2–4) | Outline |
| 6 | Previews, approval and pull requests | Previews behind Traefik, approve and reject, re-verify, pull requests and webhooks through the GitHub App | 3, 5 | Outline |
| 7 | Ready for the beta | Egress proxy, injection tests, redaction, all owner controls, tracing, deployment | 6 | Outline |
| 8 | Real target app and full evaluation | The real target app, 20+ planted bugs, the full eval, the two-week beta | 7 | Outline |

**Why this order:**
- **Riskiest first.** The biggest unknown is whether the agent can reliably fix bugs. Milestones 2–3 build a thin version of the whole loop (a *walking skeleton*) before any UI is built around it.
- **Measure early.** The smoke eval (4) comes right after the first fix, so every later change to the agent can be measured, not guessed.
- **UI in parallel.** The portal (5) only needs the lifecycle and database from milestone 1, so it can be built alongside milestones 2–4.

**Alongside, in the stand-in repository:** phase 1 (the scaffold) runs in parallel with milestone 1 and must be done before milestone 2's sandbox work. Phase 2 (remaining features) is needed before milestone 4, which plants bugs in them.

## Current milestone: 1. Foundations

### Goal

The core everything else builds on: a Python project with its tooling and CI, a Postgres database managed by migrations, and the ticket lifecycle from spec section 8 as tested code, including the queue. No model calls, no Docker sandboxes, no UI.

### Done when

- [ ] A fresh clone can install, lint, type-check and run the tests with the commands in CLAUDE.md, and CI runs them on every pull request.
- [ ] Postgres runs locally with one command, and migrations build the schema from an empty database.
- [ ] Every transition in spec section 8 is allowed by code, and every other transition is refused, each with a test.
- [ ] `transition()` records the state change, its history row and its timeline event in one database transaction.
- [ ] The queue hands out tickets one at a time, first in first out, never the same ticket twice, and not while paused.
- [ ] Scenario tests drive tickets through the main paths of the spec (section 3 below).

### Module layout

Agreed up front so parallel tasks don't collide. Each task owns its modules.

```
cuttlefish/                     Python project root (pyproject.toml, uv.lock)
  src/cuttlefish/
    config.py                   settings (task 1.2)
    db/                         engine, sessions, models, Alembic migrations (tasks 1.2, 1.5)
    lifecycle/
      states.py                 State enum, Actor enum (task 1.3)
      rules.py                  transition table and checks, pure logic (task 1.3)
      transitions.py            transition(): rules + database (task 1.5)
      queue.py                  claim_next() and enqueue (task 1.6)
    request_types/              request-type configuration and intake validation (task 1.4)
  tests/
deploy/compose.dev.yml          local Postgres (task 1.2)
```

### Tasks

| Task | Title | Depends on | Owns |
| --- | --- | --- | --- |
| 1.1 | Project setup | — | `pyproject.toml`, tooling config, CI workflow, CLAUDE.md Commands |
| 1.2 | Database layer | 1.1 | `config.py`, `db/` (engine, sessions, Alembic set-up), `deploy/compose.dev.yml`, test database fixture |
| 1.3 | Lifecycle rules | 1.1 | `lifecycle/states.py`, `lifecycle/rules.py` |
| 1.4 | Request types and intake validation | 1.1 | `request_types/` |
| 1.5 | Core schema and `transition()` | 1.2, 1.3 | `db/models.py`, first real migration, `lifecycle/transitions.py` |
| 1.6 | The queue | 1.5 | `lifecycle/queue.py` |
| 1.7 | Lifecycle scenario tests | 1.6 | `tests/scenarios/` |

**1.1 Project setup.** Create the Python project under `cuttlefish/` with uv; configure ruff, pyright (strict) and pytest; add pre-commit hooks for the fast checks; add a GitHub Actions workflow running lint, type check and tests. Fill in the Commands section of CLAUDE.md. *Done when* a trivial test passes locally and in CI. Small; do this first.

**1.2 Database layer.** Docker Compose file for a local Postgres; settings loaded from the environment (pydantic-settings); SQLAlchemy async engine and session handling; Alembic initialised and wired to the models' metadata, with LangGraph's future checkpoint tables excluded from autogeneration; a pytest fixture that creates a fresh test database and applies migrations. *Done when* an empty first migration applies and a test can open a session against the test database.

**1.3 Lifecycle rules.** Pure logic, no database. The `State` enum (every state in spec section 8, including *Queued* and *Re-verifying*), the `Actor` enum (system, requester, owner), and the transition table: which moves are allowed, by whom, and under which conditions (for example *Needs more info* is final once the resubmission limit is reached; *Failed* only via attempt or spend limits). A function that checks a proposed move against a snapshot of the ticket and raises a clear error if it isn't allowed. *Done when* every allowed move and a broad set of forbidden ones are tested, and the table can be read side by side with spec section 8.

**1.4 Request types and intake validation.** The configuration format for request types (v1: `bug`, with the fields in spec 7.1 and its triage rules text), loaded from versioned files and validated with Pydantic. A function that validates a submission against its type, returning an error naming each missing required field. *Done when* the `bug` type loads, valid and invalid submissions are tested, and a second dummy type can be added in a test without changing any code (spec section 10, *Ready for features*).

**1.5 Core schema and `transition()`.** SQLAlchemy models and the first real migration for `tickets`, `ticket_transitions`, `timeline_events`, `model_calls` and `settings` (ARCHITECTURE.md section 7; other tables come with later milestones). `transition(ticket, to_state, reason, actor)` checks the move with the 1.3 rules, then updates the ticket and inserts the history row and timeline event in one transaction. *Done when* a refused move changes nothing, an accepted one writes all three rows, and a failure part-way leaves no partial change.

**1.6 The queue.** Entering *Queued* records the stage the ticket waits for and when it joined. `claim_next()` takes the oldest queued ticket with `SELECT … FOR UPDATE SKIP LOCKED`, moves it into its stage through `transition()`, refuses while the pause flag is set, and refuses while another ticket holds the agent (spec 7.4). *Done when* tests show first-in-first-out order, a rejected ticket going to the back, two concurrent claims never getting the same ticket, and nothing claimed while paused.

**1.7 Lifecycle scenario tests.** Tests that drive tickets through the spec's flows using only lifecycle functions (no agent): the happy path to *Merged*; rejections up to *Rejected (final)*; an "anything else" rejection that doesn't count; resubmission up to the *Needs more info* limit; *Needs owner* sent back; *Failed* retried; cancellation; expiry to *Expired, no response*. *Done when* each flow passes and any gap found in the rules is fixed or raised as a spec question.

### Running tasks in parallel

```
Session waves            Cuttlefish                                   Stand-in repository
──────────────           ─────────────────────────────────────        ───────────────────
Wave A (1 session)       1.1 Project setup                            Phase 1: scaffold
Wave B (3 sessions)      1.2 Database ║ 1.3 Lifecycle rules ║ 1.4 Request types   (continues)
Wave C (1 session)       1.5 Core schema and transition()
Wave D (1 session)       1.6 Queue
Wave E (1 session)       1.7 Scenario tests
```

- **Up to four sessions at once:** the three wave B tasks plus the stand-in. Wave B is where most of the time is saved.
- **Each parallel session works in its own worktree and branch,** for example:
  ```bash
  git -C ~/Projects/Cuttlefish worktree add ../Cuttlefish-1.3 -b feat/1.3-lifecycle-rules
  cd ~/Projects/Cuttlefish-1.3 && claude
  ```
- **Avoiding conflicts:** each task changes only the modules it owns (table above). Shared files are the exceptions:
  - `pyproject.toml` and `uv.lock`: add only the dependencies your task needs. If they conflict after another task merges, rebase and re-run `uv lock` rather than merging the lock file by hand.
  - CLAUDE.md Commands: add only the commands your task creates.
- **Interfaces between parallel tasks are fixed in advance:** 1.5 uses 1.3's `State` enum and checking function, and 1.2's session handling. If a task needs to change one of these, it says so in its pull request so the dependent task can follow.
- **Merge order:** 1.1 first; wave B in any order; then 1.5, 1.6, 1.7. Each pull request is reviewed by the owner before merging.

## Later milestones (outlines)

### 2. Agent harness, offline
The model gateway (budget check, call, spend record, trace span) with a scripted fake model; the `model ⇄ tools` loop as a LangGraph subgraph; `specify_graph` and `implement_graph` with the Postgres checkpointer; sandbox containers built from the stand-in, with the tools, read-only protected paths and the diff check; commit-per-step working copies and resume after a crash. *Ends with* a scripted fake model "fixing" a planted bug in the stand-in inside a real sandbox, and a killed worker resuming from its last step. Several parallel tracks: gateway, sandbox, graphs.

### 3. First real fix end to end
A command-line entry point that submits a report and runs triage, specify, implement and verify with the real model; prompts for each stage; tool output limits. *Ends with* at least one planted bug fixed for real, with its spend recorded and its trace viewable in Jaeger.

### 4. Smoke evaluation
The evaluation harness with the pin file, planted-bug format, referee and hidden regression tests, the control, scoring and the report. *Ends with* `cuttlefish-eval --tier smoke` producing a report for about 5 bugs.

### 5. Portal and intake
FastAPI endpoints, the React portal (ticket list, ticket page, live timeline, owner controls), the intake button, login through a signed token, redaction at intake. Can start once milestone 1 is done.

### 6. Previews, approval and pull requests
Preview containers, Traefik routing and forward auth, preview expiry and the limit of 3; approve and reject with comment classification; re-verify after approval; the GitHub App, the repository mirror, pull requests and webhooks.

### 7. Ready for the beta
The egress proxy and network rules; planted injection reports; remaining owner controls and timers; tracing everywhere; deployment to a server with backups.

### 8. Real target app and full evaluation
Build the real target app, plant 20+ bugs that slip past its suite, write referee and hidden regression tests, run the full evaluation, then the two-week beta (spec 13.2).
