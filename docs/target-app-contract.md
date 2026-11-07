# Cuttlefish: Target app contract

*Contract version 1, November 2026.*

This is what a target app must provide so Cuttlefish can work on it. It is the **source of truth**: target app repositories keep a copy, noting the contract version they follow. Changes here bump the version and must be copied to every target app.

Background: [SPEC.md](SPEC.md) 13.1 (target app requirements), [ADR-0008](adr/0008-target-app-stack.md) (stack), [ADR-0011](adr/0011-separate-target-app-repository.md) (separate repository), [ARCHITECTURE.md](ARCHITECTURE.md) sections 5 and 6 (harness, sandbox, previews).

## 1. The `.cuttlefish.yml` file

At the root of the target app's repository:

```yaml
contract: 1

runtime:
  node: "22"                    # Node.js major version for sandbox and preview images
  package_manager: pnpm

commands:
  install: pnpm install --frozen-lockfile
  build: pnpm build
  start: pnpm start             # must listen on $PORT
  seed: pnpm db:reset           # recreate the database from scratch with seed data
  test: pnpm test:all           # the full existing suite: unit and end-to-end (spec 7.5, check 3)
  test_unit: pnpm test:unit
  test_e2e: pnpm test:e2e
  test_file: pnpm exec playwright test {path}   # run one end-to-end test file
  lint: pnpm lint
  typecheck: pnpm typecheck

app:
  health_path: /api/health      # returns 200 once the app is ready

editable:                       # the only paths the agent may change in Implement
  - src/**

acceptance_tests_dir: e2e/cuttlefish/   # the only place the agent may write in Specify

protected:                      # never writable by the agent (spec 7.4)
  - .cuttlefish.yml
  - .github/**
  - e2e/**
  - tests/**
  - "**/*.test.ts"
  - "**/*.test.tsx"
  - package.json
  - pnpm-lock.yaml
  - "*.config.*"
  - tsconfig.json
  - .env*
  # plus the database schema and migration paths, wherever the ORM keeps them
```

- Paths are glob patterns relative to the repository root.
- `protected` wins over `editable` when both match.
- Protected paths are only protected **from the agent**. People change them as normal.
- The exact folder names (`src/`, `e2e/`, `tests/`) may differ, as long as the file describes the real layout.

## 2. Behaviour the commands must have

| Requirement | Why |
| --- | --- |
| **Every command works with no network access**, after `install` has run once while building the image. | Sandboxes have no outbound network (spec section 9). |
| **Exit code 0 means success, anything else means failure.** | Verification reads exit codes, not output (spec 7.5). |
| **`test_e2e` and `test_file` start the app themselves** (for example with Playwright's `webServer` setting) and seed the database first. | One command must run a test with nothing else prepared. |
| **Tests are deterministic.** No dependence on the current time, randomness or test order. Use a fixed clock and the seed data. | A flaky test makes "fails on the original code" meaningless (spec 13.1). |
| **`test` finishes in about 2 minutes.** | It runs on every attempt (spec 13.1). |
| **`seed` always produces the same data**, including the seeded test accounts. | Previews and acceptance tests rely on it (spec 7.6). |
| **No paid or external services on the main paths**, or they are mocked. | Tests must be reliable and offline (spec 13.1). |
| **CI runs `test`, `lint` and `typecheck` on every pull request.** | It keeps Cuttlefish's pull requests checked after approval (spec 7.7). |

## 3. Preview support

When the environment variable `CUTTLEFISH_PREVIEW=1` is set:
- the route `/cuttlefish/preview-login` signs the visitor in as a seeded test account and redirects to `/`,
- that route **must not exist** when the variable is unset.

Cuttlefish checks the visitor's portal session before routing them to a preview ([ARCHITECTURE.md](ARCHITECTURE.md) section 6), so this route never exposes the real app.

## 4. Later parts of the contract

Not needed until Cuttlefish's intake is built; listed so the target app is designed with them in mind:
- **"Report a bug" button:** the target app includes Cuttlefish's intake script on its pages (spec 7.1).
- **Identity token:** the target app can sign a short-lived token naming the signed-in user, with a key shared with Cuttlefish. The format is settled when this is built ([ARCHITECTURE.md](ARCHITECTURE.md) section 8).
