# Cuttlefish: Target app contract

*Contract version 2, November 2026. Version 2 adds the "Report a bug" button and the identity token (section 4).*

This is what a target app must provide so Cuttlefish can work on it. It is the **source of truth**: target app repositories keep a copy, noting the contract version they follow. Changes here bump the version and must be copied to every target app.

Background: [SPEC.md](SPEC.md) 13.1 (target app requirements), [ADR-0008](adr/0008-target-app-stack.md) (stack), [ADR-0011](adr/0011-separate-target-app-repository.md) (separate repository), [ARCHITECTURE.md](ARCHITECTURE.md) sections 5 and 6 (harness, sandbox, previews).

## 1. The `.cuttlefish.yml` file

At the root of the target app's repository:

```yaml
contract: 2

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
| **`test_unit`, `test_e2e` and `test_file` pass extra arguments on to Vitest or Playwright.** Cuttlefish appends reporter options, for example `--reporter=json`, so a package script must end with the test runner's command. | The agent's `run_tests` tool and verification need per-test results ([ARCHITECTURE.md](ARCHITECTURE.md) section 5). |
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

## 4. The "Report a bug" button and the identity token

Requests are filed from a button in the target app (spec 7.1), and Cuttlefish reuses the app's login ([ADR-0009](adr/0009-intake-button-and-portal.md)). The app signs a short-lived token naming the signed-in user; Cuttlefish checks it and starts its own session.

Both parts are switched on by environment variables. **When they are unset, neither exists**, so the app's own tests and its offline commands are unaffected.

| Variable | Meaning |
| --- | --- |
| `CUTTLEFISH_URL` | The portal's base address, for example `https://cuttlefish.example.org` |
| `CUTTLEFISH_IDENTITY_KEY` | The key shared with Cuttlefish, at least 32 bytes. A secret: never sent to the browser |

### 4.1 The button

Every page includes Cuttlefish's script while a user is signed in:

```html
<script src="{CUTTLEFISH_URL}/button.js" data-token-url="/api/cuttlefish/token" defer></script>
```

The script draws the button. When it is clicked, the script asks the app for a token (4.2), then opens the portal in a new tab by submitting a form (`POST {CUTTLEFISH_URL}/auth/token`, fields `token` and `next`), with *Page or URL* set to the page the requester was on. A form is used so the token never appears in a URL, browser history or server logs. The app does nothing else; the script belongs to Cuttlefish.

### 4.2 The token endpoint

`POST /api/cuttlefish/token`, called by the script from the app's own pages:

- signed in: `200` with `{"token": "<token>"}`,
- not signed in: `401`,
- `CUTTLEFISH_IDENTITY_KEY` unset: `404`.

### 4.3 The token

A JSON Web Token (RFC 7519), signed with **HS256** using `CUTTLEFISH_IDENTITY_KEY`:

| Claim | Value |
| --- | --- |
| `aud` | `"cuttlefish"` |
| `sub` | The user's ID in the app, as a string. Stable: Cuttlefish identifies the user, and the owner, by it |
| `name` | Display name |
| `email` | Email address |
| `iat` | Issued at, in seconds |
| `exp` | Expiry: at most 300 seconds after `iat` |

Cuttlefish refuses a token with another algorithm, a wrong signature or audience, a missing claim, a lifetime over 300 seconds, an `iat` in the future, or an expiry in the past (allowing 30 seconds of clock difference for both).

**Test vector.** Both sides test against it. With the key `cuttlefish-contract-test-vector-key-0001` (UTF-8 bytes) and these claims, in this order, serialised without spaces:

```json
{"aud":"cuttlefish","sub":"user-1","name":"Ada Lovelace","email":"ada@example.com","iat":1795000000,"exp":1795000300}
```

and the header `{"alg":"HS256","typ":"JWT"}`, the token is:

```
eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJhdWQiOiJjdXR0bGVmaXNoIiwic3ViIjoidXNlci0xIiwibmFtZSI6IkFkYSBMb3ZlbGFjZSIsImVtYWlsIjoiYWRhQGV4YW1wbGUuY29tIiwiaWF0IjoxNzk1MDAwMDAwLCJleHAiOjE3OTUwMDAzMDB9.TC8JpnsFItja_LlQP7vDw_v2Qk9-tjDsCwyoEO99isU
```

Libraries may order claims differently, which changes the token but not its validity. The app's test should check that a token it signs **verifies** with the key and carries the right claims; Cuttlefish's test checks that it accepts the token above (with its clock set inside the token's lifetime).
