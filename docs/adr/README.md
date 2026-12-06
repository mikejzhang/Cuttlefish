# Architecture decision records

Each file here records one major decision: the situation, what was decided, what else was considered, and what follows from it. [ARCHITECTURE.md](../ARCHITECTURE.md) describes the system as it is; these records explain why.

## Rules

- One decision per record, numbered in order: `NNNN-short-title.md`.
- Once a record is **Accepted**, it isn't rewritten. If the decision changes, a new record **supersedes** it, and the old one's status is changed to *Superseded by ADR-NNNN*.
- Statuses: *Proposed*, *Accepted*, *Superseded*.

## Template

```markdown
# ADR-NNNN: Title

- **Status:** Proposed
- **Date:** YYYY-MM-DD

## Context
The situation and the requirements that force a choice. Link spec sections.

## Decision
What we will do.

## Alternatives considered
Each option, and why it wasn't chosen.

## Consequences
What becomes easier, what becomes harder, and what we now have to do.
```

## Index

| ADR | Decision | Status |
| --- | --- | --- |
| [0001](0001-record-architecture-decisions.md) | Record architecture decisions | Accepted |
| [0002](0002-python-and-fastapi.md) | Python and FastAPI for Cuttlefish | Accepted |
| [0003](0003-postgres-system-of-record.md) | Postgres as the system of record and the queue | Accepted |
| [0004](0004-two-layer-orchestration.md) | Two layers: our own lifecycle state machine, LangGraph inside agent stages | Accepted |
| [0005](0005-own-agent-harness.md) | Our own agent harness on the Anthropic SDK | Accepted |
| [0006](0006-docker-sandboxes-and-previews.md) | Docker sandboxes and previews, Traefik, and network isolation | Accepted |
| [0007](0007-opentelemetry-tracing.md) | OpenTelemetry for tracing; timeline and spend stay in Postgres | Accepted |
| [0008](0008-target-app-stack.md) | Target app stack | Accepted |
| [0009](0009-intake-button-and-portal.md) | Intake button, separate portal, and login via signed token | Accepted |
| [0010](0010-github-app.md) | A GitHub App for repository access and pull requests | Accepted |
| [0011](0011-separate-target-app-repository.md) | The target app in its own repository, pinned for evaluation | Accepted |
| [0012](0012-presidio-redaction.md) | Microsoft Presidio for redacting personal data | Accepted |
| [0013](0013-docker-sdk-for-python.md) | The Docker SDK for Python to manage sandboxes | Accepted |
