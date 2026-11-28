# ADR-0013: The Docker SDK for Python to manage sandboxes

- **Status:** Accepted
- **Date:** 2026-11-28

## Context

- The worker starts and stops sandbox containers and runs commands in them "through the Docker API" ([ADR-0006](0006-docker-sandboxes-and-previews.md), [ARCHITECTURE.md](../ARCHITECTURE.md) section 6). Previews will need the same in milestone 4.
- The sandbox must be locked down precisely: no network, read-only bind mounts over the working copy, a read-only root file system, no capabilities, and limits on memory, CPU, processes and time. Each of these is an option on container creation, so a client that sets them clearly is easier to review.
- Commands need their exit code, output and duration, and a time limit (spec 7.5 reads exit codes).
- The harness and worker are async (Python's `asyncio`); Docker calls must not block the event loop.
- The code is type-checked with pyright in strict mode.

## Decision

- **The Docker SDK for Python** (`docker` on PyPI, Docker's own client, also called docker-py), with the `types-docker` stubs from typeshed.
- Calls run in a worker thread with `asyncio.to_thread`, so the event loop never blocks.
- All Docker access goes through `cuttlefish.sandbox`; nothing else imports the SDK.

## Alternatives considered

- **aiodocker.** Natively async, but much less widely used, with thinner documentation and no type stubs. Every sandbox call already waits on a container, so a thread per call costs nothing that matters.
- **Running the `docker` command line as a subprocess.** No dependency, but options become strings, errors come back as text to parse, and it needs the CLI in the worker's image.
- **The Docker Engine HTTP API directly (for example with httpx).** Full control, but it rebuilds what the SDK already does: streaming exec output, build contexts, error types.

## Consequences

- The worker's image needs the `docker` package but not the Docker CLI.
- The SDK is synchronous, so each call holds a thread while it runs. With one ticket worked on at a time (spec 7.4), that is a handful of threads.
- Some low-level calls (`exec_create`, `exec_start`, `build`) are only partly typed, and their uses carry narrow pyright ignores.
