# ADR-0008: Target app stack

- **Status:** Accepted
- **Date:** 2026-11-06

## Context

The target app's stack must be decided before Cuttlefish work starts (13.5): the sandbox, the checks in 7.5, previews and login reuse all depend on it. Development starts against a small stand-in app on the same stack; the real target app comes later.

The target app must be (13.1):
- a small but real web app,
- well tested, with unit tests and end-to-end browser tests at roughly 85% line coverage,
- deterministic, with seed data,
- fast: the full suite in about 2 minutes,
- free of paid external services on its main paths,
- covered by CI on every pull request.

Bug reports describe what a user did in the browser, so acceptance tests are naturally browser tests (7.3).

## Decision

- **Next.js with TypeScript**, as a full-stack app.
- **Playwright** for end-to-end browser tests, including the acceptance tests the agent writes.
- **Vitest** for unit tests.
- **ESLint** and **tsc** for the lint and type checks (7.5).
- **SQLite** through an ORM (Prisma or Drizzle, chosen when the stand-in is built), with seed data.
- **Auth.js** for login, which Cuttlefish reuses ([ADR-0009](0009-intake-button-and-portal.md)).
- **GitHub Actions** runs the full suite, lint and type checks on every pull request (7.7, 13.1).
- The app lives in **its own repository**, with a small Cuttlefish configuration file naming its protected paths and its test, lint and start commands.

## Alternatives considered

- **Vite with an Express backend.** Faster to start, which shortens sandbox and preview start-up, but less widely used as a full-stack setup.
- **Postgres for the target app.** More realistic for production, but each sandbox and preview would need a database container. SQLite keeps each one to a single container with fast, deterministic tests, and the target app's schema doesn't change in v1 (section 11).
- **Cypress or Selenium for browser tests.** Playwright is faster, more reliable in CI, and can also be used by the agent to try the reported steps.
- **Keeping the stand-in app inside the Cuttlefish repository.** Simpler at first, but pull requests would go to the Cuttlefish repository and the sandbox would contain Cuttlefish's code and hidden evaluation material.

## Consequences

- Cuttlefish's sandbox image needs Node.js, pnpm and Playwright's browsers.
- Next.js starts more slowly than lighter setups, which adds to preview and attempt times; measured during the stand-in phase.
- The real target app (13.1) must use this stack, or this record is superseded and the sandbox adjusted.
