# ADR-0007: OpenTelemetry for tracing; timeline and spend stay in Postgres

- **Status:** Accepted
- **Date:** 2026-11-06

## Context

- Each ticket has a readable activity timeline: every step, files read and changed, tests run, time per stage and running cost (7.8).
- The evaluation reports median time and cost per fix and is compared across runs (section 10).
- Developing the agent needs a way to see, for one ticket, where time and money went and what the agent did at each step.

The first two are **product data** that requesters and the owner rely on, and spend enforces the budget, so they must never be lost. The third is a **developer tool**.

## Decision

- **OpenTelemetry** instruments the API and worker. Each ticket stage is a trace; each LangGraph node, tool run and model call is a span. Model-call spans use OpenTelemetry's generative AI attribute names (model, input tokens, output tokens).
- Traces are exported with OTLP to **Jaeger**.
- **The timeline and spend live in Postgres**, not in the traces. One helper, `record_step()`, writes the timeline event and opens the span together, so they can't drift apart.
- Evaluation runs tag traces with the run and bug IDs.

## Alternatives considered

- **Logs only.** Disconnected lines with no structure per ticket; hard to see one ticket's whole story.
- **LangSmith** (LangChain's tracing product). Integrates closely with LangGraph, but it is a proprietary service, and tracing written for it doesn't move to other tools.
- **Building the timeline from the traces.** Avoids writing two things, but traces may be sampled or dropped, and the timeline and spend must be durable.
- **Langfuse or Grafana Tempo as the viewer.** Both accept OpenTelemetry. Jaeger is the simplest to run first; because OpenTelemetry is vendor-neutral, the viewer can be changed later without touching instrumentation.

## Consequences

- Instrumentation is written once and works with any OpenTelemetry-compatible viewer.
- Jaeger is one more container to run.
- Developers must use `record_step()` rather than writing timeline events or spans separately.
