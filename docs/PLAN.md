# Cuttlefish: Plan for v1

*December 2026. Current milestone: **4. Previews, approval and pull requests**.*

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
| 3 | First real fix, measured | Agent · Evaluation · Portal | A planted bug fixed for real; `cuttlefish-eval --tier smoke` writes a report | Done |
| 4 | **Previews, approval and pull requests** | Previews · Approval · GitHub | A ticket goes from report to a merged pull request | **Current** |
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

### 3. First real fix, measured (done, December 2026)

Built in [#31](https://github.com/mikejzhang/Cuttlefish/issues/31) (Agent), [#32](https://github.com/mikejzhang/Cuttlefish/issues/32) (Evaluation) and [#33](https://github.com/mikejzhang/Cuttlefish/issues/33) (Portal), with follow-ups #45, #42 and #48:
- real prompts for triage, Specify and Implement, with prompt caching and handling for the stop reasons a real model returns; `cuttlefish-run`; Jaeger in the development Compose file;
- `cuttlefish-eval` with `check`, 5 planted stand-in bugs, hidden regression tests, 12 labelled triage requests, scoring in fresh sandboxes, the control, tiers and spending caps;
- the live timeline over server-sent events, the owner's controls (pause, cancel, retry, send back, override triage), resubmission, and real runs on the ticket page;
- spec changes: *Failed* when the model can't carry on (0.12, #41) and when the system can't run the work, after a time limit (0.13, #51, #52).

Results: Opus 5.5 took all 5 planted bugs to *Preview ready* with `cuttlefish-run` for $1.13 in all (#46). The first smoke run fixed 5 of 5 for $0.77 ([report](../eval/reports/20261226T183046Z-smoke.md)), and so did the control.

Learned:
- **A checkpoint can need no code.** The first real fix worked with the prompts as written, so task 3.3 closed with its results on the issue instead of an empty pull request.
- **The stand-in's bugs are too easy to separate Cuttlefish from the control.** Both fixed every one. Harder material (multi-file fixes, vague reports, bugs that need the owner, planted injections) comes with the real target app in milestone 6.
- **The budget check is very cautious.** It prices each call at the full 16,000-token output allowance (about $0.32), while the largest real output was about 1,000 tokens. Worth revisiting when the per-ticket limit is set from data (13.3).
- **Hidden material leaks through git.** Planted bugs committed on top of the stand-in's history let the agent read the fix with `git show`. Planted repositories now have one commit and no history (#50).
- **Failing work needs a time limit.** A sandbox that couldn't start was retried about 1,200 times in 45 minutes, holding the queue, until spec 0.13 added the system-fault exit (#52).
- **Plain words for requesters.** Technical summaries leaked to requesters through the reasons of state changes; the reason is now a plain sentence and the detail goes in an owner-only event (#47).

## Current milestone: 4. Previews, approval and pull requests

### Goal

A ticket goes from a report to a merged pull request. The Previews package gives each verified change a running copy of the app behind the portal login. The Approval package lets the right person approve or reject it, classifies rejection comments and sends them back to the agent. The GitHub package re-verifies an approved change on the latest code, opens the pull request and follows it until it is merged or closed.

### Done when

- [ ] A ticket reaching *Preview ready* gets its own preview at a unique address, reachable only with a portal session, signed into a seeded test account. Previews have no outbound network, at most 3 run at once, they expire (default 72 hours) and can be recreated.
- [ ] The approver allowed by the approval mode can approve or reject (7.7). A rejection comment is classified into one of the three routes, the next run receives it, and the rejection limit ends in *Rejected (final)*. The owner can resolve flagged comments and override a classification until the new run starts.
- [ ] Approving re-runs every check in 7.5 on the latest app code. A conflict or failed check returns the ticket to implementing; a pass makes it *Approved*.
- [ ] An approved ticket gets a pull request with everything listed in 7.7, including the large-change warning, and becomes *Merged* or *Not merged* when the owner acts on it.
- [ ] Demonstrated once for real: a report fixed by the real model, tried in its preview, approved in the portal, its pull request opened by the GitHub App and merged by the owner, and the ticket showing *Merged*.

### Work packages

| Package | Repository | Owns |
| --- | --- | --- |
| **Previews** | Cuttlefish | `cuttlefish/src/cuttlefish/previews/`; `cuttlefish/src/cuttlefish/worker/previews.py` (the preview and timer loop); `cuttlefish/src/cuttlefish/api/routes/previews.py`; `portal/src/components/Preview*`; Traefik in `deploy/compose.dev.yml` and `deploy/traefik/`; `.github/workflows/ci.yml`; a migration adding `previews` |
| **Approval** | Cuttlefish | `cuttlefish/src/cuttlefish/api/routes/decisions.py`; `cuttlefish/src/cuttlefish/worker/decisions.py` (the decision loop); `cuttlefish/src/cuttlefish/worker/agent.py` and `cuttlefish/src/cuttlefish/harness/prompts.py`; the owner's override move and the attempt reset on rejection in `cuttlefish/src/cuttlefish/lifecycle/rules.py`; `portal/src/components/Decision*`; a migration adding `rejections` |
| **GitHub** | Cuttlefish | `cuttlefish/src/cuttlefish/github/`; `cuttlefish/src/cuttlefish/changes.py`; `cuttlefish/src/cuttlefish/worker/reverify.py`; `cuttlefish/src/cuttlefish/api/routes/github.py`; `portal/src/components/PullRequest*`; a migration adding `approved_changes` and `pull_requests`; a new test file in `cuttlefish/tests/e2e/`; `docs/github-app-setup.md` |

There is no stand-in package: the stand-in already has the preview login route (contract section 3) and CI. The demo plants a bug in the stand-in's `main` through an ordinary pull request; tests and the evaluation pin a commit, so they are unaffected. No package owns the rest of `lifecycle/`, `sandbox/`, `target_app/`, `evaluation/` or `.github/workflows/nightly.yml`. Changing them needs the owner's agreement first.

Each package's tests go under `cuttlefish/tests/<package>/` (`previews`, `approval`, `github`), with their own `conftest.py`. Tests may import fixtures and fakes from other packages' test folders without changing them.

**Shared files in this milestone**, in addition to `pyproject.toml`, `uv.lock` and CLAUDE.md Commands:

| File | Rule |
| --- | --- |
| `cuttlefish/src/cuttlefish/config.py` | Add settings only; don't change existing ones |
| `cuttlefish/src/cuttlefish/db/models.py` | Add your own models only |
| `cuttlefish/src/cuttlefish/db/migrations/versions/` | Add your own migrations. `main` must never have two heads: if another package's migration merges first, rebase and point yours at the new head |
| `cuttlefish/src/cuttlefish/api/app.py`, `api/services.py` | Register your own router and add your own services. GitHub also adds its background task to the lifespan |
| `cuttlefish/src/cuttlefish/worker/__main__.py` | Add your own loop |
| `cuttlefish/src/cuttlefish/worker/agent.py` | Owned by Approval; GitHub adds only the *Re-verifying* case (interface J) |
| `portal/src/pages/TicketPage.tsx`, `portal/src/api.ts` | Add your own component (one line) and your own types and fetchers |
| `docs/ARCHITECTURE.md` | Edit only the parts about your package |
| `.gitignore` | Add lines only |

**Side by side on one computer:** every worktree uses the one Postgres, with its own database name. Traefik, like Postgres and Jaeger, is one shared development service. Preview addresses, container names and labels include the database name (for example `preview-42.cuttlefish-harness.localhost`), so worktrees never reach each other's previews; tests use unique labels. GitHub tests use a fake GitHub; only the demo uses the real GitHub App.

**Planned dependencies:**
- Approval task 4.5 needs GitHub's first pull request merged, for `refresh_mirror()` and `change_size()`.
- GitHub task 4.10, the milestone demo, needs the second pull requests of Previews and Approval merged.

**Real model spend:** a few dollars, in Approval 4.6 and the demo (GitHub 4.10). Automated tests still use only the fake model.

**New dependencies:** none. GitHub is called with httpx, which moves from the development dependencies to the runtime ones (the Anthropic SDK already installs it), and PyJWT, already used for identity tokens. Traefik is decided in ADR-0006. A GitHub client library such as githubkit would need an ADR.

**Spec 0.14**, merged with this plan: while paused, triage, classifying rejection comments, previews and pull request tracking carry on (7.9); the owner can override a rejection's classification until the new run starts (7.7, section 8).

**Spec 0.15**, agreed while planning Approval: while a rejection comment is flagged, only the owner decides, in every mode, and may treat it as a rejection, approve anyway, or dismiss it with a message to the requester; a rejection resets the attempt count (7.4, 7.7).

### Interfaces

**A′. What a run is told (Approval provides, GitHub writes one kind).** Extends milestone 3's interface A. When a stage run starts, the reason of the ticket's latest move into *Queued* goes into the run's first message, depending on who made it:
- the owner: `<owner_note>`, trusted, as now;
- a requester's or owner's rejection (from *Preview ready* or *Expired, no response*): the comment, in `<rejection_comment>` tags, treated as data like the report (spec 9);
- the system, from *Re-verifying*: why re-verification failed (conflicting files, or the failed checks). GitHub writes it as the move's reason.

**G. The mirror (GitHub provides, Approval uses).** `async def refresh_mirror(settings: Settings) -> str | None` in `cuttlefish.github.mirror` fetches the target app's default branch from GitHub into a bare repository at `settings.mirror_dir` and returns its head commit. Without a configured GitHub App it does nothing and returns None. The approve endpoint calls it before queueing the ticket for *Re-verifying* (ARCHITECTURE.md 6). The worker keeps reading code from `CUTTLEFISH_TARGET_APP_SOURCE` at `CUTTLEFISH_TARGET_APP_COMMIT`; in deployment that points at the mirror, so the worker never talks to GitHub.

**H. Change size (GitHub provides, Approval uses).** In `cuttlefish.changes`: `async def change_size(repo: Path, base: str, head: str, *, exclude: str) -> ChangeSize` (`files`, `lines`: added plus removed, leaving out paths under `exclude`, the acceptance tests folder), and `def is_large(size: ChangeSize, settings: OwnerSettings) -> bool` (more than `large_change_files` files or `large_change_lines` lines, 7.7).

**I. The verified commit (Approval guarantees, Previews uses).** While a ticket is in *Preview ready* or *Expired, no response*, its working copy's `HEAD` is the verified commit, and nothing changes the working copy. Previews copies that commit into its own folder and never runs in the working copy.

**J. Running *Re-verifying* (GitHub provides).** `async def run_reverify(deps: WorkerDeps, ticket_id: int) -> None` in `cuttlefish.worker.reverify`. GitHub adds `case State.RE_VERIFYING: await run_reverify(deps, ticket.id)` to `agent_step()` and changes nothing else in `agent.py`.

**K. Who decides (Approval).** From *Preview ready*, by the owner's approval mode (7.7): *requester confirms*: the ticket's own requester; *owner decides alone*: the owner; *either can approve*: the ticket's requester or the owner. From *Expired, no response*, and while a rejection comment is flagged for the owner: the owner, in every mode (spec 0.15). Anyone else gets 403; a wrong state gets 409.

**L. The ticket page (all three).** Each package serves its own endpoint (`GET /api/tickets/{id}/preview`, `/decision`, `/pull-request`) and draws its own component, filtered by the viewer's visibility as the ticket page is. Every change a component shows is written with a timeline event through `record_step()` or `transition()`, so milestone 3's live stream (interface E) refreshes the page.

### Previews: tasks

**4.1 Preview containers.**
- A swappable preview data source (7.6), with the seed-data source only: it runs `commands.seed`.
- A preview is started from the ticket's verified commit (interface I), copied into its own folder, from the target app's sandbox image: `build`, `seed`, then `start` on `$PORT`, with `CUTTLEFISH_PREVIEW=1`, until `health_path` answers.
- Previews have no outbound network access and hold no secrets.
- The `previews` table: ticket, commit, container, address, started, expires, stopped and why.

*Done when* Docker tests show a preview starting from a commit, answering its health check and `/cuttlefish/preview-login`, and failing to reach the outside network.

⇒ **Pull request 1: preview containers.**

**4.2 Routing, login and the preview loop.**
- Traefik in `deploy/compose.dev.yml`, routing each preview's address from its container labels.
- The login check (ARCHITECTURE.md 6): the preview link goes through the API, which, given a portal session, issues a short-lived token for that ticket and redirects to the preview, whose address swaps it for its own cookie; Traefik's forward auth checks that cookie on every request.
- A worker loop starts a preview for each ticket in *Preview ready* or *Expired, no response* that has none for its commit, and stops previews of tickets that have moved on. At most 3 run; starting a fourth stops the oldest. Previews expire after the owner's `preview_expiry_hours`. A stopped preview is started again only when someone asks (`POST /api/tickets/{id}/preview`).
- The loop carries on while the pipeline is paused (7.9).

*Done when* tests show the limit, expiry, recreation and the stop when a ticket moves on, and a Docker test reaches a preview through Traefik with a valid token and is refused without one.

⇒ **Pull request 2: routing, login and the preview loop.**

**4.3 Previews on the ticket page.** The preview link, its state (starting, running, stopped and why), when it expires, told to the requester (7.6), and a button to recreate a stopped one.

*Done when* the component is tested, and a preview is opened by hand from the ticket page of a real `cuttlefish-run` ticket (steps in the pull request).

⇒ **Pull request 3: previews on the ticket page.** Closes the issue.

### Approval: tasks

**4.4 Reject, classify and send back.**
- `POST /api/tickets/{id}/reject` with a required comment, redacted like a report, allowed by interface K. It records a `rejections` row waiting to be classified; while one is waiting, approve and reject return 409.
- The decision loop in the worker, like triage: one gateway call per comment (stage `classify`, a small output limit, structured output), returning a route and a one-sentence reason:
  - *fix is wrong*: *Queued, to implement*; *misunderstood the bug*: *Queued, to specify*; either becomes *Rejected (final)* at the rejection limit. The move's actor is the person who rejected, its reason the comment.
  - *anything else*, or a refused or unaffordable call: the ticket stays where it is, flagged for the owner, and the requester is told the owner will review the comment.
- The owner resolves a flagged comment: one of the two routes, optionally with a note for the agent, or dismiss it with a message to the requester, who can then decide again (approving anyway arrives with 4.5). The owner can also switch a queued rejection to the other route until the run starts: the new owner move *Queued* → *Queued* in `rules.py` (spec 0.14).
- Both rejection moves reset the attempt count, so a revision gets fresh attempts (spec 0.15): a one-line change to those moves in `rules.py`.
- The classification and its reason are on the timeline. The next run is told why it is running (interface A′).
- The portal: a reject form for whoever may decide, and the owner's view of flagged comments.

*Done when* tests cover each route, the limit, a refused call, the owner's resolution and override, every refusal (wrong role, wrong state, comment waiting), and the comment reaching the next run's first message as data.

⇒ **Pull request 1: reject, classify and send back.**

**4.5 Approve and the large-change mark** (after GitHub's first pull request merges).
- `POST /api/tickets/{id}/approve`, allowed by interface K: `refresh_mirror()` (interface G), then *Queued, to re-verify*. Approvals during a pause stay queued (7.9). The owner approving while a comment is flagged settles that comment.
- When a ticket reaches *Preview ready*, its change size (interface H) is recorded in an owner-visible `change_size` event, and the ticket page marks a large change prominently (7.7).
- The portal: approve beside reject, saying who can decide in the current mode.

*Done when* tests cover approval in each mode, from *Expired, no response*, during a pause, and the mark for changes on both sides of the threshold.

⇒ **Pull request 2: approve and the large-change mark.**

**4.6 Real rejections.** With the real model on a planted stand-in bug, reject one preview with a "the fix is wrong" comment and another with a "you misunderstood the bug" comment, and check that each is classified correctly and the revised attempt takes the comment into account (spec 10, *End to end*). Tune the classification prompt if needed.

*Done when* both runs are recorded with their classification, outcome and spend.

⇒ **Pull request 3: real rejections.** Closes the issue. If no code changed, the results go on the issue instead.

### GitHub: tasks

**4.7 The GitHub App, the mirror and change size.**
- Sign-in as the GitHub App: a JWT signed with its private key, swapped for an installation token, cached until shortly before it expires. Tokens never appear in a URL or on disk.
- The mirror and `refresh_mirror()` (interface G); `change_size()` and `is_large()` (interface H).
- The `approved_changes` table (ticket, the base commit it was rebased onto, the change as a binary diff including the acceptance test, change size, large-change flag, summary) and the `pull_requests` table (ticket, number, address, branch, status).
- A fake GitHub for tests: httpx's mock transport for the API, and a local bare repository to push to.
- `docs/github-app-setup.md`: creating the App (contents and pull requests read and write, the `pull_request` event), installing it on the target app's repository, and the settings.

*Done when* tests cover the token exchange and cache, refreshing the mirror against the fake, and change size.

⇒ **Pull request 1: GitHub App, mirror and change size.** Merge early: Approval 4.5 needs it.

**4.8 Re-verify** (interface J).
- The worker fetches the latest code from `CUTTLEFISH_TARGET_APP_SOURCE` into the ticket's working copy and rebases the change onto it, recording the new base commit.
- It runs every check in 7.5 again with the existing `verify()`; the frozen acceptance test must still fail on the new base.
- If everything passes: in one transaction, the `approved_changes` row and the move to *Approved*.
- A conflict or failed check: *Queued, to implement* on the new base, with the reason (interface A′). A change that can't be resolved within the rules: *Needs owner* with evidence (7.4a).
- It respects pause, is safe to repeat after a crash, and the system-fault watch covers it.

*Done when* tests with the fake sandbox cover a clean rebase, a conflict, a failed check and a resume, and a Docker test re-verifies a fix on the real stand-in after a new upstream commit.

⇒ **Pull request 2: re-verify.**

**4.9 Pull requests and merge tracking.**
- An API background task opens a pull request for each *Approved* ticket without one: a branch `cuttlefish/ticket-<id>` from the approved base with the change as one commit, and a body with the plain-language summary, the acceptance test, links to the ticket and its timeline (`CUTTLEFISH_PUBLIC_URL`), the total cost and, if large, the large-change warning (7.7). It never opens two for one ticket, even after a crash.
- `POST /api/github/webhook` checks the signature and handles repeated deliveries; a periodic check of open pull requests catches missed events (ADR-0010). Merged: *Merged*. Closed unmerged: *Not merged*, with the owner's last comment on the pull request as the reason if there is one.
- The pull request link and state on the ticket page.
- An end-to-end test: the fake model and the real stand-in sandbox, approved, re-verified, a pull request opened on the fake GitHub, merged, and the ticket *Merged*.

*Done when* those tests pass, including a bad signature, a repeated delivery and a missed webhook.

⇒ **Pull request 3: pull requests and merge tracking.**

**4.10 The milestone demo** (after Previews' and Approval's second pull requests merge). The owner sets up the GitHub App on the stand-in and plants a demo bug in its `main` through an ordinary pull request. Then, with the API, the worker and the portal running: a report through the button, a real fix, the preview tried, approval in the portal, the pull request checked by the stand-in's CI and merged by the owner, and the ticket *Merged*.

*Done when* the run is recorded on the issue with its timeline, spend and the pull request's link.

⇒ Closes the issue. Any fixes the demo needs go in their own pull request first.

## Later milestones (outlines)

Each outline names its work packages. Their owned code and the interfaces between them are settled when the milestone becomes current.

### 5. Ready for the beta
- **Network:** the egress proxy and network rules.
- **Safety:** planted injection reports, redaction checks.
- **Operations:** remaining owner controls and timers, the overall monthly spend limit for live tickets (13.3; the provider's own limit is the backstop until then), tracing everywhere, deployment to a server with backups. The approval timeout and stale badges join milestone 4's preview and timer loop. The timeout fires only in the default approval mode (7.7); the lifecycle allows *Preview ready → Expired, no response* in any mode, so the timer job makes that check. A page for the owner's settings (7.9), which so far are set in the database.

*Ends with* Cuttlefish deployed and safe for real users.

### 6. Real target app and full evaluation
- **Real target app** (its own repository).
- **Planted bugs and referee tests:** 20+ bugs that slip past its suite, with referee and hidden regression tests.
- Then the full evaluation and the two-week beta (spec 13.2).
