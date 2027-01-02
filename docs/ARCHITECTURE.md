# Cuttlefish: Architecture

*Version 0.3, December 2026. Describes the v1 system in [SPEC.md](SPEC.md) v0.14.*

This document describes **what the system is**: its parts, how they connect, and the rules that hold it together. **Why** each major choice was made, and what else was considered, is recorded in the decision records in [`docs/adr/`](adr/README.md). Section numbers like "7.4" refer to the spec.

## 1. Principles

These follow from the spec and shape every part below.

1. **The model proposes, code and people decide.** The model has freedom inside an agent stage (which file to read, what to change). Whether a change is accepted is decided only by deterministic checks (7.5) and by people (7.7). No model call ever decides that work is done.
2. **Safety is enforced by the environment, not by prompts.** Request text is data (section 9). What the agent *cannot* do is enforced by sandboxing, read-only mounts, network isolation and diff checks, so a prompt injection can change the agent's moves but not the rules.
3. **Postgres is the source of truth.** Ticket state, the timeline and spend are product data and are never held only in memory. Everything else (agent checkpoints, traces, containers) can be rebuilt or lost without breaking that guarantee.
4. **Nothing is specific to bugs outside configuration.** The lifecycle, verification, previews and approval are the same for every request type, so feature requests (section 6) add configuration and one state, not a redesign.
5. **Boring infrastructure, one machine.** v1 runs one ticket at a time on one server (section 11). We add infrastructure only when a spec requirement needs it.

## 2. System overview

```
                         ┌──────────────── Target app (staging) ────────────────┐
  Requester ── uses ───▶ │  Next.js app + Auth.js login     [Report a bug] button│
                         └───────────────────────────┬──────────────────────────┘
                                                     │ redirect with signed token
                                                     ▼
  Requester / Owner ─────────────────────────▶  Traefik (reverse proxy, HTTPS)
                                                 │                      │
                         cuttlefish.<domain>     │                      │  preview-<id>.<domain>
                                                 ▼                      ▼   (after login check)
                                      ┌──────────────────┐     ┌──────────────────┐
     GitHub ◀── PRs, webhooks ───────▶│  API (FastAPI)   │     │ Preview          │
                                      │  + portal (React)│     │ containers (≤ 3) │
                                      └────────┬─────────┘     └──────────────────┘
                                               │                        ▲ starts / stops
                                               ▼                        │
                                      ┌──────────────────┐     ┌──────────────────┐
                                      │    Postgres      │◀───▶│     Worker       │
                                      │ tickets, timeline│     │ lifecycle, queue,│
                                      │ spend, checkpts  │     │ LangGraph stages,│
                                      └──────────────────┘     │ agent harness    │
                                                               └──┬────────────┬──┘
                                                 runs tools in    │            │ model calls only
                                                                  ▼            ▼
                                                     ┌──────────────────┐  ┌──────────────┐
                                                     │ Sandbox container│  │ Egress proxy │──▶ Claude API
                                                     │ (no network)     │  └──────────────┘
                                                     └──────────────────┘

  All Cuttlefish processes emit OpenTelemetry traces ──▶ Jaeger
```

There are two Cuttlefish processes, the **API** and the **worker**. They never call each other directly; they share Postgres.

## 3. Components

| Component | Responsibility | Technology | Decision |
| --- | --- | --- | --- |
| **Intake button** | A small script the target app includes. Opens the portal's intake form with *Page or URL* filled in and the user's identity attached. | TypeScript, served by the portal | [ADR-0009](adr/0009-intake-button-and-portal.md) |
| **Portal** | Ticket list, ticket pages with live timeline, preview links, approve and reject, owner controls (7.9). | React + TypeScript (Vite), TanStack Query, Server-Sent Events | [ADR-0009](adr/0009-intake-button-and-portal.md) |
| **API** | HTTP API for the portal; intake validation and redaction; sessions; GitHub (clone, push, PRs, webhooks); serves the built portal. | Python, FastAPI, Pydantic | [ADR-0002](adr/0002-python-and-fastapi.md) |
| **Worker** | Ticket lifecycle and queue, triage, the agent stages, verification, previews, timers. | Python, LangGraph, Anthropic SDK, Docker SDK | [ADR-0004](adr/0004-two-layer-orchestration.md), [ADR-0005](adr/0005-own-agent-harness.md) |
| **Postgres** | Tickets, transitions, timeline, spend, settings, the queue, LangGraph checkpoints. | Postgres, SQLAlchemy, Alembic | [ADR-0003](adr/0003-postgres-system-of-record.md) |
| **Sandbox** | One container per ticket where app code and tests run. No network. | Docker | [ADR-0006](adr/0006-docker-sandboxes-and-previews.md) |
| **Previews** | Running copies of the fixed app, one per verified ticket, at most 3 at once. | Docker, Traefik | [ADR-0006](adr/0006-docker-sandboxes-and-previews.md) |
| **Egress proxy** | The worker's only route to the internet; allows the Claude API and nothing else. | HTTP CONNECT proxy with an allowlist (for example Squid) | [ADR-0006](adr/0006-docker-sandboxes-and-previews.md) |
| **Observability** | Traces of every stage, node, tool run and model call. | OpenTelemetry, Jaeger | [ADR-0007](adr/0007-opentelemetry-tracing.md) |
| **GitHub App** | Cuttlefish's identity on GitHub: reads the target app repo, pushes fix branches, opens PRs, receives merged/closed events. | GitHub App | [ADR-0010](adr/0010-github-app.md) |
| **Evaluation harness** | Runs the real pipeline over planted bugs and scores it (section 10). | Python CLI (Typer) | Section 11 below |
| **Target app** | What Cuttlefish changes. A small stand-in app first, the real one later (13.5). Lives in its own repository. | Next.js, TypeScript, Playwright, Vitest, SQLite, Auth.js, GitHub Actions | [ADR-0008](adr/0008-target-app-stack.md), [ADR-0011](adr/0011-separate-target-app-repository.md) |

## 4. Two layers of orchestration

Cuttlefish is a **workflow that contains agents** ([ADR-0004](adr/0004-two-layer-orchestration.md)).

| | Outer layer: ticket lifecycle | Inner layer: agent stages |
| --- | --- | --- |
| Covers | Every ticket state in section 8, from *Received* to *Merged* | The work inside *Specifying* and *Implementing ⇄ Verifying* |
| Lives in | Our own state machine, stored in Postgres | LangGraph graphs, checkpointed to Postgres |
| Changes | Rarely: when a stage finishes or a person acts | After every step (node) |
| Who decides the next step | Code and people | The model inside a stage; code at the edges |
| Durable for | Days or weeks (approval waits, preview expiry) | Minutes (one stage run) |

**The boundary:** a stage run starts when the worker takes a ticket from the queue, and ends with exactly one **outcome** (for example *test written and fails on original*, *verified*, *needs owner with evidence*, *attempt limit reached*). The worker turns that outcome into one lifecycle transition. Inside an Implement run, the worker also makes the *Implementing ⇄ Verifying* transitions at the `verify` node's boundary: one before it runs, and one back after a failed verify with attempts left (which counts the attempt). Those are the only transitions made mid-run. LangGraph never writes ticket state; the lifecycle never looks inside a stage's checkpoints.

### 4.1 Outer layer: the lifecycle state machine

- **One module owns every transition.** The allowed transitions in section 8 are written as a table in code. A single function, `transition(ticket, to_state, reason, actor)`, checks the move is allowed and, **in one database transaction**, updates the ticket, inserts a row in `ticket_transitions` and inserts a timeline event. An illegal move raises an error. No other code changes `tickets.state`.
- **Request types are configuration.** Each type (v1: `bug`) is a versioned file in the repo describing its intake fields and triage rules. The lifecycle has no type-specific branches. Adding `feature` means adding a file, the *Awaiting scope approval* state and the scope gate (section 6).
- **The queue is the *Queued* state.** A queued ticket stores which stage it is waiting for (`Specifying`, `Implementing` or `Re-verifying`) and when it joined the queue. The worker claims the oldest one with `SELECT … FOR UPDATE SKIP LOCKED`, so a ticket can never be claimed twice.
- **Timers are rows, not sleeping code.** Preview expiry, the approval timeout and stale badges are stored as deadlines and checked by a periodic job, so a restart never loses them.

### 4.2 Inner layer: agent stages

Each agent stage is a LangGraph graph, defined once and run once per ticket per stage:

```
specify_graph:    model ⇄ tools  →  run_on_original  → (fails for the right reason?) → outcome
implement_graph:  model ⇄ tools  →  verify (4 checks, plain code)  → (all pass?) → outcome
                         ▲                     │ no, attempts left
                         └─────────────────────┘
```

- **Nodes are functions; checkpoints follow every node.** The Postgres checkpointer saves the graph's state after each node: the conversation, counters, and the current commit of the ticket's working copy (4.3).
- **Each run has its own thread ID**, for example `ticket-42-implement-2`. The number increases each time a ticket re-enters a stage (after a rejection, a send-back or a retry), so a new run never continues an old one.
- **Verification is plain code.** The `verify` node runs the four checks in 7.5 and reads their exit codes. It makes no model call.
- **Limits are edges.** Attempt and spend limits, and the *Needs owner* exit (7.4a), are conditions on edges, checked in code.
- **Re-verifying (7.7) is plain code, not a graph** (`worker/reverify.py`). It makes no model call: it saves the verified change in refs, fetches the latest code from the mirror, applies the change on it as one commit, moves the ticket's base commit there and runs `verify` again. Every step can be repeated, so after a crash or a pause it simply starts again from the saved change.
- **The `model ⇄ tools` loop is our own harness**, written once and reused by both graphs with different prompts and tool permissions ([ADR-0005](adr/0005-own-agent-harness.md)).

### 4.3 Resume after a crash (section 8)

- On start-up the worker finds tickets that were mid-stage and resumes each from its **latest checkpoint**. At most one step is repeated.
- **The working copy must match the checkpoint.** A checkpoint saves the agent's memory, not the files it edited. So each ticket's code is a git working copy on a persistent volume, and the harness **commits after every step that changes files**. Each checkpoint records that commit; on resume the working copy is reset to it.
- **Spend is never lost.** Each model call's cost is written to `model_calls` as soon as the response arrives (5), independently of checkpoints.
- **A round that fails is retried, for a limited time (7.4).** The worker resumes the ticket from its checkpoint on the next round. If the ticket's state, attempts and latest checkpoint stay the same for the owner's time limit (default 10 minutes), the worker moves it to *Failed* as a system fault, with the error for the owner, and the queue moves on (`worker/faults.py`). A node that fails part-way doesn't count as progress, because its checkpoint is only saved when it finishes.

### 4.4 Pause and cancel (7.9)

- The owner's **pause** flag and **cancel** requests are rows in Postgres. The harness checks them **before every node**. If set, the run stops cleanly after the current step; the checkpoint is already saved.
- On unpause, paused runs resume from their checkpoint and the queue starts again. Approvals made during a pause stay *Queued*, waiting for *Re-verifying*, until then.
- Timers keep running while paused: previews still expire and approval timeouts still fire, because those are not agent work.

## 5. The agent harness and model calls

[ADR-0005](adr/0005-own-agent-harness.md) explains why we build our own harness on the Anthropic SDK rather than using LangChain or the Claude Agent SDK.

**Tools.** The model can only act through tools, and each tool runs inside the ticket's sandbox:

| Tool | Specify | Implement | Notes |
| --- | --- | --- | --- |
| `list_files`, `read_file`, `search` | ✓ | ✓ | Read anything in the target app's repo |
| `write_file`, `edit_file` | Acceptance test file only | Application source only | Path rules from the target app's Cuttlefish config |
| `run_command` | ✓ | ✓ | Runs inside the sandbox; no network; time limit |
| `run_tests` | ✓ | ✓ | Structured results from Vitest or Playwright |
| `finish` | ✓ | ✓ | Ends the loop with the model's claimed outcome, which code then checks |
| `escalate_to_owner` | | ✓ | Must name the blocking test or the needed schema or configuration change (7.4a) |

**Protected paths are enforced three times** (7.4, section 9):
1. `write_file` and `edit_file` refuse paths outside the stage's allowed set.
2. Existing tests, CI configuration, configuration files and the frozen acceptance test are **mounted read-only** in the sandbox, so `run_command` cannot change them either.
3. The `verify` node checks the full diff against the ticket's base commit and **fails** if any protected path changed.

**The frozen acceptance test** (7.3) is stored in Postgres with its hash when Specify completes. Verify copies that stored version into the sandbox and checks the hash, so it is the version that runs, whatever happens in the working copy.

**The model gateway.** Every model call, in every stage and in triage, goes through one function:

1. **Check the budget** against the ticket's remaining spend, using the worst-case cost of the call (its maximum output tokens). Refuse if it could go over.
2. **Call the model** through the Anthropic SDK.
3. **Record the spend** immediately: a `model_calls` row with model, token counts, cost and duration.
4. **Emit a trace span** with the same details (section 9).

The conversation is kept in **Anthropic's native message format**, not LangChain's, so token usage and prompt caching come straight from the SDK. One model is used for every stage until the first full eval (13.6); the model is a setting, not code.

**Context.** Long agent runs can outgrow the model's context window. The harness truncates large tool outputs and keeps stable content (instructions, repo overview) at the start of the conversation so it can be cached. Summarising older turns is left until runs show it is needed (section 14).

## 6. Sandbox, previews and the network

[ADR-0006](adr/0006-docker-sandboxes-and-previews.md) explains the choices.

**Sandbox (7.4).** One container per ticket, built from the target app's image, with the ticket's working copy mounted in. It runs on a Docker network with **no outbound access**. It holds no secrets: no Claude API key, no GitHub credentials. It is destroyed when the ticket leaves the agent stages and recreated from the working copy if needed.

**Previews (7.6).**
- A verified change gets a preview container (`cuttlefish.previews`). It runs from the sandbox's image, on a copy of the verified commit in its own folder, never in the working copy. Its main process builds the app, prepares its data and starts it with `CUTTLEFISH_PREVIEW=1`. A Docker health check on the app's `health_path` says when it is ready.
- Where preview data comes from is an interface. v1 has only the **seed data** source, so bug-specific data can be added after v1 without changing previews.
- Each preview container carries Docker labels naming its address, `preview-<ticket>.<database name>.<domain>`. **Traefik** sees the labels and routes to the container once it is healthy. The database name keeps worktrees side by side apart, as they share one Traefik in development.
- **Login check:** a preview link points at the API. If the visitor has a portal session, the API signs a one-minute link pass for that one preview and redirects to the preview's address. Traefik's *forward auth* asks the API about every request to a preview:
  - a valid link pass is swapped for a cookie pass for that preview's address only;
  - a valid cookie pass, while its preview runs, lets the request through;
  - anyone else is sent to the portal.

  The swap happens inside forward auth, because Traefik returns its non-2xx answers to the visitor as they are. So the app never sees a pass, and no extra route is needed. This works the same on `*.localhost` in development, where one cookie can't cover every preview address, and in production. Inside the preview, the app's preview-only route signs the tester into a seeded test account. Their real account is never used.
- The worker's **preview loop** (`worker/previews.py`):
  - starts a preview for each ticket in *Preview ready* or *Expired, no response*;
  - stops it when the ticket moves on or gets a newer verified commit;
  - enforces **at most 3** (stopping the oldest) and the owner's **expiry** (default 72 hours).

  A stopped preview starts again only when someone asks from the ticket page; the API records the request and the loop starts it. The loop never checks the pause flag (7.9). Each change is a timeline event, so ticket pages follow it live.
- Previews join an **internal** Docker network, which has no route out, and hold no secrets. Traefik joins that network too, to reach them. A preview refuses to start on a network that isn't internal.

**Network rules (section 9):**

| From | Can reach | Cannot reach |
| --- | --- | --- |
| Sandbox | Nothing | Anything |
| Preview | Traefik (incoming only, on an internal network) | Anything outbound |
| Worker | Postgres, Docker, Jaeger, the Claude API **through the egress proxy** | Anything else, GitHub included |
| API | Postgres, GitHub, Jaeger | |

**GitHub sign-in.** The API signs in as the GitHub App ([ADR-0010](adr/0010-github-app.md)) with a short-lived JSON Web Token signed by the App's private key, and swaps it for an installation token, kept in memory until 5 minutes before it expires (`cuttlefish/github/app.py`). Git gets the token as an HTTP header through environment variables, so it is never in a URL, a process's arguments or a file.

**Pull requests.** A background task in the API (`cuttlefish/github/background.py`) opens one pull request per *Approved* ticket and follows it. The `pull_requests` row is written first and its ticket is unique; the commit is built in the mirror with fixed author and dates, so building it again gives the same commit; and an existing pull request from the branch is adopted. So a crash at any point finishes the pull request rather than opening a second. Merges and closes arrive by signed webhook (`POST /api/github/webhook`), and a periodic check of open pull requests catches missed ones; applying the same event twice changes nothing. Opening waits while the pipeline is paused; tracking doesn't (7.9).

**Why GitHub work is in the API, not the worker:** the spec allows the agent's process to reach the model provider and nothing else. So the API keeps a **local mirror** of the target app's repository on a shared volume. It fetches from GitHub, and it pushes fix branches and opens PRs. The worker only reads from and writes to the mirror. For re-verify after approval, the API fetches the latest code into the mirror before the ticket is queued.

**The Docker socket.** The worker starts and stops containers, which needs access to Docker. That access is powerful, so only the worker has it, and the model never gets a shell on the host: every tool runs inside a sandbox container.

## 7. Data

Postgres holds everything durable ([ADR-0003](adr/0003-postgres-system-of-record.md)). The main tables:

| Table | Holds |
| --- | --- |
| `tickets` | Type, current state, queued-for stage, intake fields (redacted), triage result, counters (attempts, rejections, resubmissions), spend limit, base commit |
| `ticket_transitions` | Every state change: from, to, reason, actor, time |
| `timeline_events` | Every step shown on the activity timeline (7.8), with a requester or owner visibility level |
| `model_calls` | One row per model call: ticket, stage, model, tokens, cost, duration |
| `acceptance_tests` | Each acceptance test version for a ticket: content, hash, whether it failed on the original |
| `rejections` | Each rejection comment (redacted), who wrote it and from which state, its status (waiting, flagged, sent back, final, dismissed, dropped), the classification and its reason, the route taken after any owner override, and the owner's note or message. At most one waiting or flagged per ticket |
| `previews` | Ticket, commit, container, address, status, started, ready, expires, stopped and why |
| `approved_changes` | Each change that passed re-verification: the commit it was rebased onto, the change as a binary diff (acceptance test included), its size, large-change flag and summary |
| `pull_requests` | At most one per ticket: number, address, branch, status, large-change flag, the owner's reason if closed unmerged |
| `screenshots` | Stored files, visible to the owner only (section 9) |
| `users` | Identity from the target app's login: external ID, display name, role (requester or owner) |
| `settings` | Owner configuration (7.9) and the pause flag |

- **Migrations:** Alembic, written from SQLAlchemy models, reviewed before commit. `downgrade` is written for development; production only moves forward, fixing mistakes with a new migration.
- **LangGraph's checkpoint tables** are created and managed by its library, not by Alembic, and are excluded from autogenerated migrations.
- **Redaction** (section 9): report text and logs pass through Microsoft Presidio before they are stored ([ADR-0012](adr/0012-presidio-redaction.md)). Screenshots are stored as-is.
- **Duplicate detection** in v1 is part of the triage model call, which sees summaries of open tickets and of recent unmerged ones (7.2). Embedding search with pgvector is planned for the Hardening phase (12).

## 8. Identity and access (7.1)

- The target app's **"Report a bug" button** sends the requester to the portal with a **short-lived token signed by the target app**, naming the user. The API checks the signature with a key the two share, then sets its own session cookie. Cuttlefish has no passwords and no sign-up.
- The **owner** is identified by the target app's user ID in Cuttlefish's configuration.
- The portal, previews and the target app's staging build sit under **one parent domain**. Previews don't rely on the portal's cookie reaching them; each preview address gets its own short-lived cookie (section 6).
- **Fallback** for target apps with no login: magic-link email sign-in, with requesters seeing only their own tickets.
- The token is a JSON Web Token signed with HS256, and the button sends it to the portal in a form post, so it never appears in a URL. The exact format, with a test vector, is in the [target app contract](target-app-contract.md), section 4.

## 9. Observability

[ADR-0007](adr/0007-opentelemetry-tracing.md) explains the split.

- **Traces** (OpenTelemetry, viewed in Jaeger) are for developers. Each ticket stage is a trace; each node, tool run and model call is a span. Model calls use OpenTelemetry's generative AI attribute names (model, input and output tokens). Traces may be sampled or lost.
- **The activity timeline and spend** (Postgres) are for requesters and the owner, and must never be lost.
- **One helper writes both.** `record_step()` inserts the timeline event and opens the span, so the two can't drift apart.
- **Live updates:** the API listens for new timeline events with Postgres `LISTEN/NOTIFY` and pushes them to open ticket pages over Server-Sent Events.
- **Evaluation runs** tag every trace with the run and bug ID, so a slow or expensive eval ticket can be opened and inspected.

## 10. A ticket's path through the system

| Spec step | What happens | Where |
| --- | --- | --- |
| Request (7.1) | Button → portal form → validate → redact → `tickets` row in *Received* | Portal, API |
| Triage (7.2) | One model call, not queued; result and reason recorded | Worker (triage loop) |
| Queue (7.4) | *Queued, to specify*; claimed when the agent is free | Worker (agent loop) |
| Specify (7.3) | `specify_graph`; test must fail on the base commit; test frozen in `acceptance_tests` | Worker, sandbox |
| Implement ⇄ Verify (7.4, 7.5) | `implement_graph`; commit after each change; verify runs the 4 checks; on *Preview ready*, the change's size goes in an owner-only `change_size` event, so the ticket page can mark a large change | Worker, sandbox |
| Preview (7.6) | Preview container started; link on the ticket | Worker, Traefik |
| Decide (7.7) | Approve or reject, by whoever the approval mode names. The API records a rejection comment as waiting; the worker's decision loop classifies it with one model call, since only the worker holds the model key, and sends the ticket back (*Queued*, the comment as the move's reason) or flags the comment for the owner, who settles it in the portal. Approving, allowed once no comment is being read (the owner may approve over a flagged one), goes on to re-verify | Portal, API, worker |
| Re-verify (7.7) | `POST /approve`: the API fetches the latest code into the mirror (if GitHub can't be reached, nothing moves and the approver tries again) → *Queued, to re-verify* → *Re-verifying*: rebase and the 4 checks | API, worker |
| Approved (7.7) | API pushes the branch and opens the PR with summary, test, links, cost and large-change flag | API, GitHub |
| Close (7.7) | Webhook → *Merged* or *Not merged* | API |

The worker runs independent loops: the **agent loop** (one ticket at a time), the **triage loop** (new reports, right away), the **decision loop** (classifying rejection comments, right away, even while paused; `worker/decisions.py`), and the **preview and timer loop** (starting and stopping previews, expiry, timeouts, stale badges).

## 11. Evaluation harness (section 10)

- One command: `cuttlefish-eval --tier smoke` or `--tier full`. Its code is the `cuttlefish.evaluation` package, so it shares Cuttlefish's tooling and tests; `eval/` holds only the material.
- **It runs the real pipeline**, not a copy of it, against a separate Cuttlefish database. For each planted bug and run it: checks out the target app with the bug planted, submits the requester-style report, lets the pipeline run to *Preview ready* (or a final state), then scores the result.
- **Hidden material lives in the Cuttlefish repo** under `eval/`, never in the target app's repository: the planted-bug patches, reports, referee tests, hidden regression tests, true fix sizes, the labelled triage set and the injection reports. The agent can't see it because it is never placed in a sandbox the agent works in, only in the fresh sandbox used for scoring.
- **The target app version is pinned** in `eval/target-app.lock` (repository URL and exact commit). The harness clones that commit for every run, so results are reproducible and the planted bugs always apply ([ADR-0011](adr/0011-separate-target-app-repository.md)).
- **Scoring** runs the referee and hidden regression tests in a fresh sandbox, measures change size, and records the metrics in section 10.
- **The control** (one model call with the report and the code) runs from the same command, through the same model gateway, so its cost is measured the same way.
- **Output:** a JSON and a Markdown report per run, in the same format every time, under `eval/reports/`.
- Eval spending has its own budget, separate from live tickets (13.3).

## 12. Deployment

- **One Linux server** running Docker Compose: Traefik, API, worker, Postgres, egress proxy, Jaeger, plus sandbox and preview containers created by the worker.
- **Domains:** the portal at `cuttlefish.<domain>`, previews at `preview-<id>.<domain>` (needs wildcard DNS), and the target app's staging build at `app.<domain>`.
- **Secrets:** the Claude API key only in the worker; the GitHub App key only in the API; neither ever in a sandbox or preview.
- **Deploys** run Alembic migrations before starting the new API and worker.
- **Backups:** daily Postgres dumps. Everything else can be rebuilt from Postgres and the repositories.
- The hosting provider is not chosen yet (section 14).

## 13. Repository and conventions

**Two repositories:**
- **`Cuttlefish`** (this one):
  ```
  cuttlefish/     Python: API, worker, lifecycle, harness, sandbox, previews
  portal/         TypeScript: portal and intake button
  eval/           Hidden evaluation material (the harness's code is in cuttlefish/evaluation/)
  deploy/         Docker Compose, Traefik and proxy configuration
  docs/           SPEC.md, ARCHITECTURE.md, adr/
  ```
- **The target app** in **its own repository**, starting with the stand-in ([ADR-0011](adr/0011-separate-target-app-repository.md)). Cuttlefish clones it into sandboxes and opens PRs against it, and it must never contain Cuttlefish's code or the hidden evaluation material. The two READMEs link to each other. The stand-in is [`mikejzhang/cuttlefish-standin`](https://github.com/mikejzhang/cuttlefish-standin) (private). What a target app must provide, including its `.cuttlefish.yml`, is defined in the [target app contract](target-app-contract.md).

**Conventions:**
- **Python:** uv, ruff, pyright (strict), pytest. **TypeScript:** pnpm, ESLint, tsc. pre-commit runs the fast checks; GitHub Actions runs everything.
- **Testing Cuttlefish without spending money:** the model gateway accepts a **scripted fake model**, so the lifecycle, the graphs and the harness are tested with no API calls. Sandbox tests run against the stand-in app. Real model calls happen only in the smoke and full evals.
- **Every major decision gets an ADR** in `docs/adr/`. A decision that changes is superseded by a new ADR, not edited.

## 14. Open questions

| Question | When it gets decided |
| --- | --- |
| Hosting provider and domain | Before the first deploy |
| Whether the harness needs to summarise older turns to stay within context | After the first smoke evals show typical run lengths |
| Which egress proxy, and how it is configured | When the worker is first containerised |
| Which model for each stage | After the first full eval (13.6) |

## 15. Decision records

| ADR | Decision |
| --- | --- |
| [0001](adr/0001-record-architecture-decisions.md) | Record architecture decisions |
| [0002](adr/0002-python-and-fastapi.md) | Python and FastAPI for Cuttlefish |
| [0003](adr/0003-postgres-system-of-record.md) | Postgres as the system of record and the queue |
| [0004](adr/0004-two-layer-orchestration.md) | Two layers: our own lifecycle state machine, LangGraph inside agent stages |
| [0005](adr/0005-own-agent-harness.md) | Our own agent harness on the Anthropic SDK |
| [0006](adr/0006-docker-sandboxes-and-previews.md) | Docker sandboxes and previews, Traefik, and network isolation |
| [0007](adr/0007-opentelemetry-tracing.md) | OpenTelemetry for tracing; timeline and spend stay in Postgres |
| [0008](adr/0008-target-app-stack.md) | Target app stack |
| [0009](adr/0009-intake-button-and-portal.md) | Intake button, separate portal, and login via signed token |
| [0010](adr/0010-github-app.md) | A GitHub App for repository access and pull requests |
| [0011](adr/0011-separate-target-app-repository.md) | The target app in its own repository, pinned for evaluation |
| [0012](adr/0012-presidio-redaction.md) | Microsoft Presidio for redacting personal data |
| [0013](adr/0013-docker-sdk-for-python.md) | The Docker SDK for Python to manage sandboxes |
