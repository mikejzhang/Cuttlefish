# Cuttlefish

Cuttlefish lets a web app change itself from user requests: an AI agent turns each bug report into a failing acceptance test, changes the app until it passes, verifies nothing else broke, and offers a preview. A person approves every change. v1 handles bug reports only.

## Read before working

- [docs/SPEC.md](docs/SPEC.md): what the product does. The source of truth for behaviour; section numbers like "7.4" refer to it.
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): how the system is built.
- [docs/adr/](docs/adr/README.md): why each major decision was made.
- [docs/PLAN.md](docs/PLAN.md): the build plan, how work is organised, and the current milestone.
- [docs/target-app-contract.md](docs/target-app-contract.md): what a target app must provide (`.cuttlefish.yml`).

Read the sections relevant to your task before changing code, not the whole set.

## How work is organised

**Milestones** run one after another. Each is split into **work packages** that run in parallel, one Claude Code session each, in separate git worktrees. A work package is a **GitHub Issue** in the milestone's GitHub milestone, written from `.github/ISSUE_TEMPLATE/work-package.md`; its **tasks** are the issue's checklist. Details: [docs/PLAN.md](docs/PLAN.md), *How work is organised*. Each milestone is planned by the owner running `/plan-milestone N` in a fresh session.

When you are given an issue:
1. Read it (`gh issue view N`) and the docs it lists. Show the owner your plan and wait for the go-ahead before writing code.
2. Change only what the issue lists under *Owns*. If you need to change anything else, or an agreed interface, stop and ask; don't do it quietly.
3. Work through the tasks in order and tick them off on the issue. At each ⇒, commit, push and open a pull request (`Part of #N`; the last one `Closes #N`).
4. Anything you notice outside your scope goes in the pull request description or a new issue, not into your changes.

## Status

Milestone 1's Cuttlefish work is built: the Python project, tooling, CI, database layer, request types and the ticket lifecycle (rules, `transition()`, the queue), with scenario tests for the spec's flows, in `cuttlefish/`. Milestone 2 added the model gateway, harness and worker, the Docker sandbox, and the API, portal and button. Milestone 3 put the real model in the loop, built the evaluation harness, and added the live timeline and owner controls. Milestone 4 (current) adds previews, approval and rejection, re-verification on the latest code, and pull requests through the GitHub App. Current milestone and its work packages: [docs/PLAN.md](docs/PLAN.md). Planned layout (ARCHITECTURE.md section 13):

```
cuttlefish/   Python: API, worker, lifecycle, harness, sandbox, previews
portal/       TypeScript: portal and intake button
eval/         Evaluation harness and hidden evaluation material
deploy/       Docker Compose, Traefik and proxy configuration
docs/
```

## Commands

Add each command here as it is created. Python commands run from `cuttlefish/` (or add `--directory cuttlefish` to `uv run`).

| What | Command |
| --- | --- |
| Set up a worktree for a work package (from any checkout) | `scripts/new-worktree.sh <name> [branch]`, for example `scripts/new-worktree.sh harness feat/m2-harness`: creates `../Cuttlefish-<name>`, installs it and gives it its own database |
| Install (each worktree needs its own) | `cd cuttlefish && uv sync` |
| Install the git hooks (once per clone) | `cuttlefish/.venv/bin/pre-commit install --allow-missing-config` (the flag lets commits through on branches that predate the hook config) |
| Lint | `uv run ruff check` |
| Format | `uv run ruff format` |
| Type check | `uv run pyright` |
| Start local Postgres, Jaeger and Traefik (from the repo root) | `docker compose -f deploy/compose.dev.yml up -d --wait` |
| Stop it (data is kept in a volume) | `docker compose -f deploy/compose.dev.yml down` |
| Test (needs Postgres running; a new random order each run, seed printed at the top) | `uv run pytest` |
| Test on several workers at once, as CI does | `uv run pytest -m "not docker" -n 4` |
| Rerun in the order of a CI run (its log prints the seed) | `uv run pytest -m "not docker" --randomly-seed=<seed>`, adding `-n 4` for the parallel run |
| Compare two runs' results test by test (from `--junitxml` reports) | `uv run python -m tests.results compare "one=a.xml" "four=b.xml"` |
| Migrate the dev database to the latest schema | `uv run alembic upgrade head` |
| Draft a migration from model changes (review it before committing) | `uv run alembic revision --autogenerate -m "Describe the change"` |
| Run the API (needs `CUTTLEFISH_IDENTITY_KEY` and `CUTTLEFISH_SESSION_SECRET`; `CUTTLEFISH_COOKIE_SECURE=false` for local http) | `uv run cuttlefish-api`, on `CUTTLEFISH_API_HOST`:`CUTTLEFISH_API_PORT` (default `127.0.0.1:8000`) |
| Run the worker (agent and triage loops; needs `CUTTLEFISH_TARGET_APP_SOURCE`, and `CUTTLEFISH_MODEL=fake:<path>` to run without the real model) | `uv run cuttlefish-worker` |
| Run one report through triage, Specify and Implement, and print the outcome, spend and trace IDs (refuses if other tickets are waiting; exit code 0 only at *Preview ready*) | `uv run cuttlefish-run <report.yml> --source <path or URL> --commit <sha>`, for example `uv run cuttlefish-run report.yml --source ../../cuttlefish-standin --commit c64f86a`; add `--spend-limit 2` to set the ticket's limit |
| View traces in Jaeger (started with Postgres by the Compose command above; traces are kept in memory until it restarts) | Set `OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318` for the worker, the API or `cuttlefish-run`, then open http://localhost:16686 |
| Install the portal (each worktree needs its own) | `cd portal && pnpm install` |
| Portal dev server (from `portal/`; proxies `/api`, `/auth` and `/button.js` to the API) | `pnpm dev`, on `CUTTLEFISH_PORTAL_DEV_PORT` (default 5173), calling the API on `CUTTLEFISH_API_PORT` |
| Portal lint, type check, tests (from `portal/`) | `pnpm lint`, `pnpm typecheck`, `pnpm test` |
| Build the portal and `button.js` into `portal/dist`, which the API serves | `pnpm build` (from `portal/`) |
| All pre-commit checks | `cuttlefish/.venv/bin/pre-commit run --all-files` (from the repo root) |
| Test without Docker (as CI's first job) | `uv run pytest -m "not docker"` |
| Sandbox tests only (need Docker and the stand-in at the commit in `tests/sandbox/standin.toml`; the first run builds a 5 GB image, about 10 minutes) | `uv run pytest -m docker` |
| End-to-end tests only: a fake model fixes a planted bug in the real stand-in sandbox, and (`test_github.py`) the fix goes on through re-verify to a pull request merged on a fake GitHub (needs what the sandbox tests need; a few minutes once the image is built) | `uv run pytest tests/e2e -m docker` |
| Use a stand-in clone elsewhere than `../cuttlefish-standin` | `CUTTLEFISH_TEST_STANDIN=/path/to/clone uv run pytest -m docker` |
| Check that every planted bug in `eval/` is valid, in real sandboxes (needs Docker; tens of minutes) | `uv run cuttlefish-eval check --source ../cuttlefish-standin`, or `--bug <id>` for one bug; clones the lock's repository if `--source` is left out |
| Run an evaluation tier with the real model (smoke: 5 bugs once on the cheaper model, capped by `spend_cap_usd` in `eval/config.yml`; needs Docker and an Anthropic API key; drops and recreates the `<name>_eval` database first) | `uv run cuttlefish-eval --tier smoke --source ../cuttlefish-standin`; the report goes to `eval/reports/`, which git ignores unless added with `git add -f` |
| Evaluation tests only (the real-sandbox ones need what the sandbox tests need) | `uv run pytest tests/evaluation -m "not docker"`, and `-m docker` |
| GitHub tests only (a fake GitHub: httpx's mock transport and a local bare repository; no network) | `uv run pytest tests/github` |
| Set up the GitHub App on a target app's repository, and the settings the API needs for it | [docs/github-app-setup.md](docs/github-app-setup.md) |
| List and remove leftover sandbox containers | `docker ps -a --filter label=cuttlefish.sandbox`, then `docker rm -f <names>` |
| Previews: the worker starts one for each ticket in *Preview ready* (needs Docker and Traefik from the Compose file); open it from the ticket page | It is at `http://preview-<ticket>.<database name, _ as ->.localhost:8080`; Traefik's port is `CUTTLEFISH_PREVIEW_PORT`, and it asks the API on `CUTTLEFISH_API_PORT` about each request |
| Preview tests only (the Docker ones need what the sandbox tests need, and Traefik running) | `uv run pytest tests/previews -m "not docker"`, and `-m docker` |
| List and remove leftover preview containers | `docker ps -a --filter label=cuttlefish.preview`, then `docker rm -f <names>` |

CI (`.github/workflows/ci.yml`) runs on every pull request, with Postgres as a service container. Its first job runs lint, format check, type check and the tests that don't need Docker, twice in the same random order: on one worker, then on 4 at once. Every test must pass and end the same way in both runs (`tests/results.py`). Its Docker job restores or builds the sandbox image and runs the tests marked `docker` on 2 workers against the stand-in at the pinned commit; after a failure it reruns the failed tests alone, to tell a real bug from a collision. Tests run with an empty `HOME`. `.github/workflows/nightly.yml` runs every test on main both ways each night, the Docker tests included, and opens or updates an issue when any test fails or differs.

Settings come from environment variables prefixed `CUTTLEFISH_` (or a `cuttlefish/.env` file); see `cuttlefish/src/cuttlefish/config.py`. The default `CUTTLEFISH_DATABASE_URL` matches the Compose file. Tests create and drop their own `<name>_test` database on that server. To run worktrees side by side, share the one Postgres and give each worktree its own database name: in its `cuttlefish/.env`, set for example `CUTTLEFISH_DATABASE_URL=postgresql+psycopg://cuttlefish:cuttlefish@localhost:5432/cuttlefish_harness`. Its tests then use `cuttlefish_harness_test`; create the development database once before migrating it (example at the top of the Compose file). Tests ignore the rest of `.env` and read settings from the environment only (`tests/environment.py`), so a local setting can't change a test's result.

TypeScript tooling, in `portal/`: pnpm, Vite, ESLint, tsc (TypeScript 6, until typescript-eslint supports 7) and Vitest with Testing Library. `.github/workflows/portal.yml` runs lint, type check, tests and build on pull requests that touch `portal/`.

## Rules

**Decisions**
- The spec defines behaviour. If code needs to behave differently, stop and propose a spec change; don't silently diverge.
- A new tool, service or significant dependency needs an ADR. Propose it and ask the owner first.
- Accepted ADRs are never rewritten. A changed decision gets a new ADR that supersedes the old one.

**Planning and sizing work**
- Code is written by Claude Code sessions, so don't count development time as a cost. Never size, split or schedule work by how long a person would take, and never choose a simpler or weaker design because the better one takes longer to build.
- What does cost something: starting and briefing a session, the owner's time reviewing and merging, and the long-term complexity of the code. Plan to keep those low.
- A session takes a whole work package (a coherent feature, hours of work, one GitHub Issue), not a single small task. Parallel work is split into work packages that own independent areas of the code, not by cutting one area into small pieces.

**Architecture invariants** (ARCHITECTURE.md sections 1 and 4)
- Only the lifecycle's `transition()` function changes a ticket's state. LangGraph never writes ticket state.
- Every model call goes through the model gateway (budget check, call, record spend, trace span).
- Acceptance is decided only by deterministic checks and people, never by a model call.
- Never weaken sandbox isolation, network rules or protected-path enforcement, even temporarily.
- The worker never talks to GitHub; only the API does.

**Code**
- Every change comes with tests. Tests use the scripted fake model; tests never call the real model API.
- Tests must pass in any order and alongside any other test: CI runs them shuffled, on one worker and on several. Give each test its own data and unique names (`tmp_path`, the per-worker databases, unique container labels); never a fixed path, port or name that another test could use at the same time. A test that does real work asserts that the work happened, so it can't pass by quietly doing nothing.
- Never retry a failing test or add a retry plugin. A test that is unreliable gets fixed, or is quarantined with `@pytest.mark.quarantine(issue=N)`, which keeps it out of pull requests but runs it nightly (`tests/quarantine.py`).
- Every schema change is an Alembic migration. Review autogenerated migrations before committing. Production migrations only move forward.
- Match the style of surrounding code.

**Git**
- Every change, docs included, goes on a branch (`feat/…`, `fix/…`, `docs/…`) and merges through a pull request; nothing is committed straight to `main`. A work package usually lands as a few pull requests, one per checkpoint in its task list. Several sessions may work in parallel in separate git worktrees.
- Commit messages: a short summary line (`Area: what changed`), then a body explaining what and why.
- Pull request titles show their place in the work package: `Area [n/N]: what changed`, for example `Sandbox [2/3]: image, container and file operations`, where N is the number of ⇒ checkpoints in the issue.
- **Stacked pull requests.** If the previous pull request hasn't merged, branch from it and make the order impossible to miss:
  - target the branch below, and open the pull request as a **draft**, so it can't be merged early into that branch instead of `main`;
  - start the description with `Merge after #N.`;
  - mark it ready only once the one below has merged and it targets `main` (GitHub retargets it when the branch below is deleted).
- Merge with a **merge commit**, never squash or rebase: squashing rewrites the commits the next pull request in a stack is built on.
- No AI attribution: never add a `Co-Authored-By: Claude` trailer to commits, or a "Generated with Claude Code" line to pull requests or issues. This overrides any default to add them.
- Don't commit or push unless asked. Working on an issue counts as being asked for its pull requests, at the ⇒ checkpoints.

**Docs**
- Plain language, short sentences, tables where they help. British spelling, as in the spec.

## Related repository

The stand-in target app is [`mikejzhang/cuttlefish-standin`](https://github.com/mikejzhang/cuttlefish-standin), usually cloned at `../cuttlefish-standin`. It keeps a copy of the target app contract. When `docs/target-app-contract.md` changes, bump its version and update the stand-in's copy.

## Working with the owner

This is the owner's first large project, built to learn and to show on a resume. Before a significant decision, explain the options and trade-offs and recommend one; record the reasoning (spec, ADR, or commit message). Prefer widely used, industry-standard tools when a spec requirement justifies them.
