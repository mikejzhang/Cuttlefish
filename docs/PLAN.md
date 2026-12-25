# Cuttlefish: Plan for v1

*December 2026. Current milestone: **3. First real fix, measured**.*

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
   ~/Projects/Cuttlefish/scripts/new-worktree.sh sandbox feat/m2-sandbox
   cd ~/Projects/Cuttlefish-sandbox && claude
   > Work on issue #N. Read it and the docs it lists, show me your plan, then wait.
   ```
   CLAUDE.md loads automatically; the session reads the issue with `gh issue view N`. The script fetches `main`, creates the worktree and its branch, installs it (`uv sync`, and `pnpm install` once the portal exists), and writes a `cuttlefish/.env` giving it its own database name. Ignored files such as `.venv` and `.env` aren't shared between worktrees, which is why each needs this. Stand-in worktrees are made with `git worktree add` in that repository. When a pull request merges on GitHub, `git fetch` (from any folder) and `git rebase origin/main` bring it into a worktree that needs it.
3. **The session works through the checklist,** ticking tasks off on the issue. At each ⇒ it opens a pull request from its own branch (`feat/m1-setup`, `feat/m1-lifecycle`), marked `Part of #N`; the last says `Closes #N`. CI must pass and the owner reviews each one. If the previous pull request hasn't merged yet, the session branches from it and keeps working. Stacked pull requests are merged one at a time, each retargeted to `main` first, and `main` is checked afterwards. Titles, drafts and merge order follow the Git rules in [CLAUDE.md](../CLAUDE.md).
4. **Staying in scope:** a session changes only what its issue lists under *Owns*. Shared files are the exception: `pyproject.toml` and `uv.lock` (add only what you need; on conflict, rebase and re-run `uv lock`), the Commands section of CLAUDE.md (add only your own commands), and any file the current milestone lists as shared, under its rules. Changing anything else, or an agreed interface, needs the owner's agreement first.
5. **When a milestone ends:** the owner runs `/plan-milestone` for the next one (step 1). Planning can start while the last pull request of the current milestone is still open, once the interfaces it builds on have merged. Finished worktrees are removed with `git worktree remove`.

## Milestones

| # | Milestone | Work packages, in parallel | Ends with | Status |
| --- | --- | --- | --- | --- |
| 1 | Foundations | Core foundations · Stand-in phase 1 | The lifecycle and queue are fully tested; the stand-in passes every contract command offline | Done |
| 2 | Agent offline and portal | Harness · Sandbox · Portal · Stand-in phases 2 and 3 | A scripted fake model "fixes" a planted bug in a real sandbox; a report can be submitted and followed in the portal | Done |
| 3 | **First real fix, measured** | Agent · Evaluation · Portal | A planted bug fixed for real; `cuttlefish-eval --tier smoke` writes a report | **Current** |
| 4 | Previews, approval and pull requests | Previews · Approval · GitHub | A ticket goes from report to a merged pull request | Outline |
| 5 | Ready for the beta | Network · Safety · Operations | Deployed and safe for real users | Outline |
| 6 | Real target app and full evaluation | Real target app · Planted bugs and referee tests, then the full eval and the beta | Spec 13.2 met | Outline |

**Why this order:**
- **Riskiest first.** The biggest unknown is whether the agent can reliably fix bugs. Milestones 2–3 build a thin version of the whole loop (a *walking skeleton*) before previews, pull requests and hardening are built around it.
- **Measure early.** The evaluation harness is built in milestone 3, alongside the first real fix, so every later change to the agent can be measured, not guessed.
- **Parallel where the code allows.** The portal only needs milestone 1, so it is built in milestone 2 alongside the harness. Milestone 1 has only one Cuttlefish package because its parts form a chain (database → rules → `transition()` → queue).

## Finished milestones

### 1. Foundations (done, November 2026)

Built in [#1](https://github.com/mikejzhang/Cuttlefish/issues/1): the Python project under `cuttlefish/` with uv, ruff, pyright (strict), pytest, pre-commit and CI; local Postgres in Docker Compose; SQLAlchemy and Alembic; the lifecycle (`State`, `Actor`, `Stage`, the transition table in `rules.py`, `create_ticket()`, `transition()`), the queue (`enqueue()`, `claim_next()`), request types (`bug.yml`, `validate_submission()`), and scenario tests for the spec's flows. The stand-in finished phase 1 ([stand-in #3](https://github.com/mikejzhang/cuttlefish-standin/issues/3)).

Learned:
- **Scenario tests find spec gaps.** Writing them raised three questions (resubmission and attempts, who checks the approval mode, who checks the approval timeout), settled in the spec before the code merged.
- **Stacked pull requests can miss `main`.** #5 and #6 merged into their base branches, not `main`, and needed #7 to land. Merge stacked pull requests one at a time, retarget each to `main` before merging it, and check `main` afterwards.

### 2. Agent offline and portal (done, December 2026)

Built in [#9](https://github.com/mikejzhang/Cuttlefish/issues/9) (Harness), [#10](https://github.com/mikejzhang/Cuttlefish/issues/10) (Sandbox) and [#11](https://github.com/mikejzhang/Cuttlefish/issues/11) (Portal):
- the model gateway with budget checks, spend records and spans, and a scripted fake model;
- `record_step()`;
- the `model ⇄ tools` loop, `specify_graph` and `implement_graph`, and the Postgres checkpointer;
- `cuttlefish-worker` with the agent and triage loops, pause, cancel and resume after a crash;
- `.cuttlefish.yml` loading, per-ticket working copies, the Docker sandbox with three layers of protected-path enforcement, and `verify()`;
- the API with sign-in by the target app's token, intake with Presidio redaction, and ticket pages;
- the React portal, and `button.js`.

An end-to-end test has a fake model fix a planted bug in the real stand-in sandbox. The stand-in finished phases 2 and 3 ([stand-in #6](https://github.com/mikejzhang/cuttlefish-standin/issues/6), [#10](https://github.com/mikejzhang/cuttlefish-standin/issues/10)) and follows contract version 2.

Learned:
- **Building finds lifecycle gaps.** *Specifying* had no exit for the spend limit. It was agreed while planning and landed as its own small pull request with a spec change (#23, spec 0.11), before the worker needed it.
- **Interfaces written as protocols let packages start together.** Sandbox merged before Harness needed it, so Harness used the real types directly and kept protocols only for what its tests swap out.
- **List every file a package may need, including CI.** The end-to-end test needed Postgres in CI's Docker job, a file another package owned. It took an owner-approved exception (#25).
- **The sandbox image is heavy.** Its first build takes about 11 minutes and makes a 5 GB image. After that a sandbox starts in about 2.5 s.
- **Current models refuse a forced `tool_choice`,** so single-answer calls such as triage use structured output (`output_config.format`).

## Current milestone: 3. First real fix, measured

### Goal

The real model fixes a planted bug in the stand-in, end to end, and every later change to the agent can be measured. The Agent package writes the real prompts for triage, Specify and Implement and adds a command that runs one report through the pipeline. The Evaluation package builds `cuttlefish-eval` and the first planted bugs. The Portal package follows real runs live and gives the owner the controls a real run needs.

### Done when

- [ ] At least one planted stand-in bug is fixed by the real model, from *Received* to *Preview ready*, with its spend recorded in `model_calls` and its trace viewable in Jaeger.
- [ ] `cuttlefish-eval check` shows every planted bug is valid: the visible suite still passes on the buggy version, and its referee test fails on the buggy version and passes on the correct one.
- [ ] `cuttlefish-eval --tier smoke` runs about 5 bugs once each with the cheaper model, and writes a JSON and a Markdown report in a fixed format.
- [ ] The ticket page updates live over server-sent events.
- [ ] The owner can pause and unpause, cancel, retry, send back and override triage, and a requester can edit and resubmit after *Needs more info*. Each goes through `transition()` and is tested.

### Work packages

| Package | Repository | Owns |
| --- | --- | --- |
| **Agent** | Cuttlefish | `cuttlefish/src/cuttlefish/{gateway,tracing,harness,worker}/`; `triage_rules` (and `version`) in `cuttlefish/src/cuttlefish/request_types/definitions/bug.yml`, not its `fields`; `deploy/compose.dev.yml` |
| **Evaluation** | Cuttlefish | `cuttlefish/src/cuttlefish/evaluation/` and the `cuttlefish-eval` command; `eval/` |
| **Portal** | Cuttlefish | `cuttlefish/src/cuttlefish/api/`; `portal/`; `.github/workflows/portal.yml`; a migration adding the notify trigger |

There is no stand-in package: planted bugs are patches kept in `eval/`, so the stand-in doesn't change. No package owns `lifecycle/`, `sandbox/`, `target_app/` or `.github/workflows/ci.yml`. Changing them needs the owner's agreement first.

Each package's tests go under `cuttlefish/tests/<area>/` (`tests/evaluation/` for Evaluation), with their own `conftest.py`. Tests may import fixtures and fakes from other packages' test folders without changing them.

**Shared files in this milestone**, in addition to `pyproject.toml`, `uv.lock` and CLAUDE.md Commands:

| File | Rule |
| --- | --- |
| `cuttlefish/src/cuttlefish/config.py` | Add settings only; don't change existing ones |
| `cuttlefish/src/cuttlefish/db/migrations/versions/` | Add your own migrations. `main` must never have two heads: if another package's migration merges first, rebase and point yours at the new head |
| `.gitignore` | Add lines only |

**Side by side on one computer:** every worktree uses the one Postgres, with its own database name, as in milestone 2. The evaluation uses a second database named `<database name>_eval` and its own workspaces folder, so an eval run never mixes with development tickets. Jaeger, like Postgres, is one shared development service. Ports for the API and portal come from settings.

**One planned dependency:** Agent task 3.3 (the first real fix) needs Evaluation's first pull request merged, for the planted bugs. Until then Agent works with the end-to-end test's planted health-check bug.

**Real model spend.** This milestone makes the first paid model calls, in Agent 3.3 and Evaluation 3.6. Expect a few tens of dollars, mostly smoke runs on the cheaper model. A spending limit is set with the model provider before 3.3 starts (13.3). Automated tests still use only the fake model.

**New dependency:** Typer, for `cuttlefish-eval` and `cuttlefish-run`, as ARCHITECTURE.md section 3 already names. It is small and widely used, so it has no ADR. Server-sent events use FastAPI's own support; if that isn't enough, the Portal session asks before adding a library.

### Interfaces

**A. Owner notes (Portal provides, Agent uses).** The note from *send back*, *retry* or *override triage* is the `reason` of the owner's transition into *Queued*. When a stage run starts, if the ticket's latest transition into *Queued* was made by `Actor.OWNER`, the Agent gives its reason to the model as the owner's note, in the stage's first message. Rejection comments (milestone 4) will arrive the same way.

**B. Report files (Agent and Evaluation).** A report file is a YAML mapping from the request type's field names to strings (for a bug: `title`, `steps_to_reproduce`, `expected_result`, `actual_result`, `page_url`), checked with the existing `validate_submission()`. `cuttlefish-run` reads one; each planted bug's `report.yml` is one.

**C. Running the pipeline (Agent provides, Evaluation uses).** These keep their signatures; they may only gain keyword arguments or optional fields with defaults:
- `run_worker(settings, *, backend=None, stop=None)` in `cuttlefish.worker.__main__`. The evaluation creates a ticket with `create_ticket()` and runs the worker until the ticket waits on a person or reaches a final state.
- `ModelGateway(client, model, sessions, *, max_output_tokens)` and `ModelGateway.call(ticket_id, stage, request)`, with `ModelRequest` from `cuttlefish.gateway`. The control calls it with stage `control`.

**D. Traces (Agent provides, Evaluation uses).** Each stage run, and each triage call, is the root span of its own trace, with `cuttlefish.ticket_id`, `cuttlefish.stage` and `cuttlefish.run` attributes. `setup_tracing(service_name)` keeps returning its `TracerProvider`, so the evaluation can add its own span processor to tag every span with `cuttlefish.eval.run_id`, `cuttlefish.eval.bug_id` and `cuttlefish.eval.repeat`.

**E. Live updates (Portal provides).** A trigger on inserts into `timeline_events` and `model_calls` calls `pg_notify('cuttlefish_ticket', <ticket id>)`. Timeline events are only written through `record_step()` and `transition()`, as now, so the trigger sees every one.

**F. Request type (Agent may change, Portal uses).** Agent may change `triage_rules` in `bug.yml`, bumping its `version`, but never its `fields`, which the intake form and resubmission use.

### Agent: tasks

**3.1 Stages on the real model.**
- Real prompts for Specify and Implement, replacing the placeholders in `harness/prompts.py`. The report stays tagged data, never instructions (spec 9).
- Stable content goes first and is marked for prompt caching: the instructions, then a repository overview from `.cuttlefish.yml` and the file tree.
- Stop reasons a real model returns, such as `max_tokens` and `refusal`, are handled.
- Decide whether to use extended thinking. If it is used, thinking tokens count in the budget check's worst case.
- Tool output limits are tuned.
- Each stage run is one trace (interface D).
- The owner's note is passed in (interface A).

*Done when* tests with the fake model cover the new handling, the cache markers and the owner's note.

⇒ **Pull request 1: stages on the real model.**

**3.2 Triage for real, `cuttlefish-run` and Jaeger.**
- The real triage prompt. For duplicates it sees summaries of open tickets and of tickets resolved in the last 30 days whose fix isn't merged (7.2). *Needs more info* names the missing details, and *Out of scope* tells feature requests that features are coming later.
- `cuttlefish-run <report.yml> --source <path or URL> --commit <sha>` creates a ticket (interface B) and runs the worker in-process until the ticket waits on a person or reaches a final state. It prints the outcome, the spend and the trace IDs.
- Jaeger (all-in-one, receiving OTLP) is added to `deploy/compose.dev.yml`, and CLAUDE.md says how to send traces to it.

*Done when* triage reaches all four outcomes with the fake model, and `cuttlefish-run` takes a ticket to *Preview ready* in a test with the fake model and the fake sandbox.

⇒ **Pull request 2: triage, `cuttlefish-run` and Jaeger.**

**3.3 First real fix** (after Evaluation's first pull request merges). Run the real model with `cuttlefish-run` on the planted stand-in bugs, and tune the prompts and limits. The pull request records each run's outcome, spend and time, and links or shows one run's trace in Jaeger. Tuning must not read the referee or hidden regression tests.

*Done when* at least one planted bug goes from *Received* to *Preview ready* with the real model.

⇒ **Pull request 3: first real fix.** Closes the issue.

### Evaluation: tasks

**3.4 Format, pin and the stand-in's planted bugs.**
- `eval/target-app.lock`: the stand-in's repository and commit (currently `main`, `c64f86a`).
- One folder per bug, `eval/bugs/<id>/`:
  - `bug.yml`: tiers and the true fix's size (files and lines);
  - `plant.patch`: turns the pinned commit into the buggy version;
  - `report.yml`: written as a requester would, symptoms only (interface B);
  - `referee/`: the hidden referee tests.
- 5–6 bugs across different features, each slipping past the visible suite.
- A few hidden regression tests in `eval/regression/`.
- About 12 labelled triage requests in `eval/triage/`, covering all four outcomes. The full set of 25 comes with the real target app (milestone 6).
- `cuttlefish-eval check`, run in real sandboxes. For each bug it checks that the patch applies, the visible suite, lint and type checks pass on the buggy version, and the referee test fails on the buggy version and passes on the pinned one. It also checks that the hidden regression tests pass on the pinned commit.

*Done when* `check` passes for every bug and fails, with a clear message, on a bug its own suite catches.

⇒ **Pull request 1: format and planted bugs.** Merge early: Agent 3.3 needs it.

**3.5 Runner, scoring and the control, against fakes.**
- Each bug and run goes through the real pipeline (interface C) in the eval database and workspaces, from a fresh clone with the bug planted.
- Scoring happens in a fresh read-only sandbox, never the one the agent used. It runs the referee and hidden regression tests on the agent's final commit, plus the visible suite, lint and type checks.
- It also measures:
  - specification rate: the frozen acceptance test run on the pinned, correct commit;
  - change size against the true fix;
  - time and cost from *Received* to *Preview ready*;
  - false escalations.
- Triage accuracy comes from the labelled set.
- The control is one gateway call with the report and the editable source, asking for a fix. That fix is applied and scored the same way.
- Every span is tagged (interface D).
- The report is written as JSON and Markdown under `eval/reports/`, in the same format every time. Metrics that this milestone can't measure (escalation recall, injection resistance and detection) are shown as not measured.

*Done when* tests with the fake model and the fake sandbox produce a full report, including the control.

⇒ **Pull request 2: runner, scoring and report.**

**3.6 Tiers, budget and the first smoke run.**
- `eval/config.yml` sets each tier's model, runs per bug, whether the control runs, and its spending cap. Smoke is about 5 bugs once each on `claude-sonnet-5-5`; full is every bug three times with the control, on the strongest model (spec 10, 13.3).
- A run stops before a bug that could take it over its cap, and the report says so.
- Reports are ignored by git unless deliberately added.
- A real `cuttlefish-eval --tier smoke` run.

*Done when* the real smoke run writes its report, which the pull request includes.

⇒ **Pull request 3: tiers, budget and the first smoke run.** Closes the issue.

### Portal: tasks

**3.7 Live timeline.**
- The notify trigger and its migration (interface E).
- The API listens on one connection per process and serves `GET /api/tickets/{id}/events` over server-sent events. Events are filtered by the viewer's visibility, as on the ticket page, and a reconnect resumes from `Last-Event-ID`.
- The ticket page uses it instead of polling, and its cost and state refresh when an event arrives.

*Done when* tests show a new event reaching an open stream, a requester's stream never carrying owner-only events, and a reconnect missing nothing.

⇒ **Pull request 1: live timeline.**

**3.8 Owner controls and resubmission.** API endpoints and portal controls, each one `transition()`:
- Pause and unpause the pipeline (`settings.paused`), with a banner while paused.
- Cancel any non-final ticket before *Approved*, with a reason.
- Retry a *Failed* ticket. It goes to *Queued, to implement* if it has a frozen acceptance test, otherwise *Queued, to specify*. It takes an optional note and an optional new spend limit, written in the same transaction.
- Send a *Needs owner* ticket back to implementing, with a required note.
- Override triage: *Duplicate*, *Out of scope* or *Needs more info* to *Queued, to specify*, with a reason.
- A requester edits and resubmits a ticket in *Needs more info*. Text is redacted again, and the ticket moves to *Triaging* or is closed by the resubmission limit (7.2).

*Done when* each action and each refusal (wrong role, wrong state) is tested in the API, and the controls in the portal.

⇒ **Pull request 2: owner controls and resubmission.**

**3.9 Real runs on the ticket page.**
- The time spent in each stage and the running cost (7.8).
- For the owner: the acceptance test (7.3, from `acceptance_tests`) and a *Needs owner* ticket's evidence (7.4a).
- For the requester: a plain-language explanation of each waiting and final state.
- Timeline events are still drawn generically from `kind`, `message`, `visibility` and `data`.

*Done when* the components are tested and the page is checked by hand on a real run from `cuttlefish-run` (steps in the pull request).

⇒ **Pull request 3: real runs on the ticket page.** Closes the issue.

## Later milestones (outlines)

Each outline names its work packages. Their owned code and the interfaces between them are settled when the milestone becomes current.

### 4. Previews, approval and pull requests
- **Previews:** preview containers, Traefik routing and forward auth, expiry and the limit of 3.
- **Approval:** approve and reject, comment classification, re-verify after approval. The API checks the approval mode (7.7) before calling `transition()`: the lifecycle lets both requester and owner decide from *Preview ready*, whatever the mode.
- **GitHub:** the GitHub App, the repository mirror, pull requests and webhooks.

*Ends with* a ticket going from report to a merged pull request.

### 5. Ready for the beta
- **Network:** the egress proxy and network rules.
- **Safety:** planted injection reports, redaction checks.
- **Operations:** remaining owner controls and timers, the overall monthly spend limit for live tickets (13.3; the provider's own limit is the backstop until then), tracing everywhere, deployment to a server with backups. The approval timeout fires only in the default approval mode (7.7); the lifecycle allows *Preview ready → Expired, no response* in any mode, so the timer job makes that check.

*Ends with* Cuttlefish deployed and safe for real users.

### 6. Real target app and full evaluation
- **Real target app** (its own repository).
- **Planted bugs and referee tests:** 20+ bugs that slip past its suite, with referee and hidden regression tests.
- Then the full evaluation and the two-week beta (spec 13.2).
