# Cuttlefish: Plan for v1

*November 2026. Current milestone: **2. Agent offline and portal**.*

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
| 1 | **Foundations** | Core foundations · Stand-in phase 1 | The lifecycle and queue are fully tested; the stand-in passes every contract command offline | Done |
| 2 | Agent offline and portal | Harness · Sandbox · Portal · Stand-in phases 2 and 3 | A scripted fake model "fixes" a planted bug in a real sandbox; a report can be submitted and followed in the portal | **Current** |
| 3 | First real fix, measured | Agent with the real model · Evaluation · Portal on real runs | A planted bug fixed for real; `cuttlefish-eval --tier smoke` writes a report | Outline |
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

## Current milestone: 2. Agent offline and portal

### Goal

A thin version of the agent's whole loop, with no real model: a scripted fake model drives the real gateway, harness, graphs and worker, working in a real Docker sandbox on the stand-in. Alongside, the portal: a requester clicks "Report a bug" in the stand-in, files a report, and follows the ticket in the portal. Real model calls, prompts and the evaluation come in milestone 3.

### Done when

- [ ] A scripted fake model writes an acceptance test that fails on a planted bug in the stand-in, then fixes the bug, and verification passes, all in a real sandbox with no network (Harness, task 2.4).
- [ ] A worker killed mid-stage resumes from its last checkpoint, repeating at most one step, with the working copy reset to that checkpoint's commit.
- [ ] Every model call goes through the gateway: budget checked first, spend recorded as it returns, a trace span emitted.
- [ ] Protected paths are enforced three times (tool, read-only mount, diff check), each with a test.
- [ ] A report submitted through the stand-in's button creates a redacted ticket, and the portal shows it in the ticket list and on its page with its timeline, the requester's view simplified and the owner's in full.
- [ ] The stand-in meets phase 2's "done when" ([stand-in #6](https://github.com/mikejzhang/cuttlefish-standin/issues/6)) and follows contract version 2.

### Work packages

| Package | Repository | Owns |
| --- | --- | --- |
| **Harness** | Cuttlefish | `cuttlefish/src/cuttlefish/{gateway,tracing,harness,worker}/`; the `acceptance_tests` table |
| **Sandbox** | Cuttlefish | `cuttlefish/src/cuttlefish/{target_app,sandbox}/`; `deploy/sandbox/`; `.github/workflows/ci.yml` |
| **Portal** | Cuttlefish | `cuttlefish/src/cuttlefish/api/`; `portal/`; `.github/workflows/portal.yml`; the `users` and `screenshots` tables and `tickets.requester_id` |
| **Stand-in phase 2** | cuttlefish-standin | Features 3–7. Started in milestone 1; only feature 6 is left ([stand-in #6](https://github.com/mikejzhang/cuttlefish-standin/issues/6)) |
| **Stand-in phase 3: intake** | cuttlefish-standin | Contract version 2: the token endpoint and the button script tag |

Each package's tests go under `cuttlefish/tests/<area>/`, with its own `conftest.py` for its fixtures. The root `tests/conftest.py` stays as it is.

**Shared files in this milestone**, in addition to `pyproject.toml`, `uv.lock` and CLAUDE.md Commands:

| File | Rule |
| --- | --- |
| `cuttlefish/src/cuttlefish/config.py` | Add settings only; don't change existing ones |
| `cuttlefish/src/cuttlefish/db/models.py` | Add your own classes; change existing ones only as listed in your issue |
| `cuttlefish/src/cuttlefish/db/migrations/versions/` | Add your own migrations. `main` must never have two heads: if another package's migration merges first, rebase and point your migration's `down_revision` at the new head |

**Side by side on one computer:** every worktree uses the one Postgres from `deploy/compose.dev.yml`, with its own database name in `CUTTLEFISH_DATABASE_URL` (for example `…/cuttlefish_harness`, whose tests then use `cuttlefish_harness_test`). Ports for the API and the portal's dev server come from settings. Containers are named and labelled per run, never with fixed names.

**One planned dependency:** Harness task 2.4 (the end-to-end test) needs Sandbox's last pull request merged. Everything before it runs against a fake sandbox.

### Interfaces

**Sandbox provides, Harness uses.** Harness writes its code against these as a `typing.Protocol` with a fake for its tests, so it doesn't wait for Sandbox. All operations are async, except the config loader.

```python
# cuttlefish.target_app
class TargetAppConfig(BaseModel): ...      # .cuttlefish.yml; accepts contract 1 and 2
def load_target_app_config(repo: Path) -> TargetAppConfig

# cuttlefish.sandbox
class WritePolicy(StrEnum):
    SPECIFY     # writes only under acceptance_tests_dir
    IMPLEMENT   # writes only to `editable` paths that aren't `protected`
    READ_ONLY   # verify and re-verify

@dataclass(frozen=True)
class FrozenTest:
    path: str          # relative to the repository root
    content: str
    sha256: str

class WorkingCopy:      # a git working copy of the target app on disk, one per ticket
    path: Path
    base_commit: str
async def create_working_copy(ticket_id: int, source: str, commit: str) -> WorkingCopy
async def open_working_copy(ticket_id: int) -> WorkingCopy

async def start_sandbox(copy: WorkingCopy, policy: WritePolicy) -> Sandbox  # async context manager
class Sandbox:
    async def list_files(self, path: str = ".") -> list[str]
    async def read_file(self, path: str) -> str
    async def search(self, pattern: str, path: str = ".") -> list[SearchMatch]   # file, line, text
    async def write_file(self, path: str, content: str) -> None          # PathNotAllowed
    async def edit_file(self, path: str, old: str, new: str) -> None     # PathNotAllowed, EditNotApplied
    async def run_command(self, command: str, timeout_s: int) -> CommandResult  # exit_code, output, timed_out, duration_ms
    async def run_tests(self, target: TestTarget) -> TestRun   # target: unit, e2e or one file; per-test results
    async def commit(self, message: str) -> str | None   # None when nothing changed
    async def reset_to(self, commit: str) -> None

async def run_acceptance_test(copy: WorkingCopy, test: FrozenTest, at_commit: str) -> TestRun
async def verify(copy: WorkingCopy, test: FrozenTest) -> VerifyResult
    # the four checks in spec 7.5 (each CheckResult: name, passed, output), plus
    # protected_paths_changed against base_commit; VerifyResult.passed only if all hold
```

Sandbox also provides the pinned stand-in commit its tests use, in `cuttlefish/tests/sandbox/standin.toml`, which Harness's end-to-end test reads.

**Harness provides, for later milestones and the portal:**
- `record_step(session, ticket, kind, message, visibility, data)` in `cuttlefish.tracing`: writes a timeline event and opens a span together (ADR-0007).
- `ModelGateway.call(...)` in `cuttlefish.gateway`: the only way to call a model. The model client comes from settings; `fake:<path>` loads a scripted fake model from a file, so a separate worker process can run one.
- `cuttlefish-worker` (`python -m cuttlefish.worker`).

**The portal draws timeline events generically** from `kind`, `message`, `visibility` and `data`. It must not depend on which kinds the harness writes.

**Portal provides:** an optional `requester_id` parameter on `create_ticket()` (its one change to `cuttlefish/lifecycle/`).

**Portal and stand-in phase 3:** [target app contract](target-app-contract.md) version 2, section 4: the button script tag, `POST /api/cuttlefish/token`, the HS256 token and its test vector. The portal serves `/button.js` and accepts `POST /auth/token`.

### Harness: tasks

**2.1 Gateway and tracing.** OpenTelemetry set-up (exporting over OTLP only when configured; Jaeger itself is milestone 3). `record_step()`. The model gateway: budget check against the ticket's remaining spend at the call's worst-case cost, the call through the Anthropic SDK, a `model_calls` row written as soon as it returns, and a span with the generative AI attribute names. A price table per model. The scripted fake model, loadable from a file. *Done when* tests show a call refused when it could go over budget, spend recorded even when the caller fails afterwards, and the span's attributes.

⇒ **Pull request 1: gateway and tracing.**

**2.2 Loop, tools and graphs.** The `model ⇄ tools` loop as a LangGraph subgraph over Anthropic's native message format, with tool output truncated. The tools in ARCHITECTURE.md section 5, mapped onto `Sandbox`, committing after every step that changes files. `specify_graph` (test written, then it must fail on the base commit, with Specify's own try limit) and `implement_graph` (the loop, then `verify`, back to the loop while attempts remain; `escalate_to_owner` accepted only with named evidence). The Postgres checkpointer; each checkpoint records the working copy's commit. An `acceptance_tests` table and migration: each version's content, hash and whether it failed on the original. *Done when* both graphs reach every outcome with the fake model and a fake sandbox.

⇒ **Pull request 2: loop, tools and graphs.**

**2.3 Worker.** `cuttlefish-worker` with two loops. **Agent loop:** `claim_next()`, run the stage's graph with thread ID `ticket-<id>-<stage>-<run>` (the run number counted from the ticket's transitions into that stage), then turn the outcome into one `transition()`, saving the frozen test in the same transaction when Specify succeeds. **Triage loop:** each *Received* ticket gets one gateway call with its type's triage rules and returns one outcome and a one-sentence reason; real prompts come in milestone 3. Before every node, stop cleanly if the pipeline is paused or the ticket has left its stage (cancelled). On start-up, resume mid-stage tickets from their latest checkpoint, resetting the working copy to its commit. *Done when* a test kills the worker process mid-stage and a restarted one finishes the stage, repeating at most one step, and pause and cancel stop a run after its current step.

⇒ **Pull request 3: worker, triage, resume.**

**2.4 End to end** (after Sandbox's last pull request merges). The worker with the real `Sandbox`. A test that plants a bug in the pinned stand-in and lets a scripted fake model take the ticket from *Queued, to specify* to *Preview ready*: an acceptance test that fails on the original, a fix, and all four checks passing. *Done when* it passes locally and in CI's Docker job.

⇒ **Pull request 4: end to end.** Closes the issue.

### Sandbox: tasks

**2.5 Target app config and working copies.** `load_target_app_config()` with Pydantic, glob matching where `protected` wins over `editable`. Working copies: clone a source (a local path or URL; the API's mirror replaces it in milestone 4) at a commit into a per-ticket folder under a configured workspaces directory, commit and reset. *Done when* the stand-in's `.cuttlefish.yml` loads, the path rules are tested both ways, and a working copy can commit and reset.

⇒ **Pull request 1: config and working copies.**

**2.6 Image and container.** `deploy/sandbox/Dockerfile`: the target app's Node version and package manager, `install` run at build time with network, Playwright's browsers included; tagged by target app commit. `start_sandbox()`: the working copy mounted in, every protected path mounted read-only on top, no network, no secrets, a resource and time limit, and removal on exit. The file operations with the write policy, `run_command`, and `commit()` and `reset_to()`. *Done when* tests show no outbound network, a write to a protected path refused by the tool and by the mount, and the container removed afterwards.

⇒ **Pull request 2: image, container and file operations.**

**2.7 Tests and verify.** `run_tests()` with per-test results from Vitest and Playwright reporters. `run_acceptance_test()` at a given commit. `verify()`: copy the frozen test in and check its hash, then the four checks in 7.5, then the diff against the base commit, failing if any protected path changed. A Docker job in `ci.yml` that checks out the stand-in at the pinned commit and runs the tests marked as needing Docker. *Done when* each check's pass and fail is tested on the stand-in, including a protected path changed by `run_command`.

⇒ **Pull request 3: tests and verify.** Closes the issue.

### Portal: tasks

**2.8 API and login.** The FastAPI app with settings and a `cuttlefish-api` command. `POST /auth/token`: verify the token as in the contract (test vector included), create or update the `users` row (external ID, name, email, role), set a signed session cookie, and redirect to `next`. The owner is the user whose ID matches a setting. `GET /api/me`. *Done when* every refusal in contract section 4.3 is tested.

⇒ **Pull request 1: API and login.**

**2.9 Intake and tickets.** `GET /api/request-types/{name}` (the form's fields). `POST /api/tickets`: validate, redact the text fields (ADR-0012), create the ticket with its requester, store an optional screenshot (owner-only). `GET /api/tickets` (all tickets, filterable by state and type) and `GET /api/tickets/{id}` (state label, triage reason, running cost for the owner, timeline filtered by the viewer's visibility). *Done when* a missing field returns an error naming it, a report's email and name are stored redacted, and a requester never receives owner-only events or screenshots.

⇒ **Pull request 2: intake and tickets.**

**2.10 Portal and button.** `portal/`: pnpm, Vite, React, TypeScript, TanStack Query, React Router, ESLint, tsc, Vitest with Testing Library. The intake form built from the request type, with inline errors; the ticket list; the ticket page with its timeline, refreshed by polling (server-sent events come in milestone 3). `button.js`, built separately, as in contract section 4.1. The API serves the built portal and script. `portal.yml` runs lint, type check, tests and build. *Done when* the flow works by hand against the stand-in (steps in the pull request) and the components are tested.

⇒ **Pull request 3: portal and button.** Closes the issue.

### Stand-in phase 3: tasks

In the stand-in repository, from its own issue:
1. Copy contract version 2 into `docs/BRIEF.md` and set `contract: 2` in `.cuttlefish.yml`.
2. `POST /api/cuttlefish/token` as in contract section 4.2, with unit tests that a signed token verifies and carries the right claims, and that the endpoint returns 401 and 404 as specified.
3. The script tag on every page while signed in, only when `CUTTLEFISH_URL` is set. Every `.cuttlefish.yml` command still works offline. ⇒ **Pull request**, closes the issue.

## Later milestones (outlines)

Each outline names its work packages. Their owned code and the interfaces between them are settled when the milestone becomes current.

### 3. First real fix, measured
- **Agent:** a command-line entry point that runs triage, specify, implement and verify with the real model; prompts for each stage, including triage (its loop is built in milestone 2); tuning tool output limits; Jaeger in the development Compose file.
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
