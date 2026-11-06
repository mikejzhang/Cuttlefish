# ADR-0002: Python and FastAPI for Cuttlefish

- **Status:** Accepted
- **Date:** 2026-11-06

## Context

Cuttlefish's own code covers the API, the ticket lifecycle, the agent stages, the sandbox and preview management, and the evaluation harness. The language choice decides which agent, model and observability libraries are available. The target app is a separate codebase with its own stack ([ADR-0008](0008-target-app-stack.md)); Cuttlefish works on its code through the sandbox, so the two don't need to share a language.

## Decision

- **Python** for all of Cuttlefish's backend code: API, worker and evaluation harness.
- **FastAPI** for the HTTP API, with **Pydantic** models for request validation, including the request-type templates (7.1).
- Async throughout (FastAPI, SQLAlchemy's async engine, the Anthropic SDK's async client).

## Alternatives considered

- **TypeScript for everything** (Node.js backend, LangGraph.js). One language across the whole project, but LangGraph, the Anthropic SDK and OpenTelemetry are most mature in Python, and Python is the expected language for AI engineering work.
- **Django.** Batteries included (admin, ORM, auth), but Cuttlefish needs few of them. It reuses the target app's login and its UI is a separate portal, while FastAPI's async model suits long-running model calls and streaming.
- **Flask.** Lighter, but no built-in validation, async or API schema generation.

## Consequences

- The project uses two languages: Python for Cuttlefish and TypeScript for the portal and the target app. That is a realistic setup, but it means two toolchains (uv, ruff, pyright, pytest; pnpm, ESLint, tsc).
- FastAPI generates an OpenAPI schema, from which the portal's API client can be generated, keeping both sides in sync.
