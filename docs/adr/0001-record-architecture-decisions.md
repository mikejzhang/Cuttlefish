# ADR-0001: Record architecture decisions

- **Status:** Accepted
- **Date:** 2026-11-06

## Context

Cuttlefish combines several technologies (Postgres, LangGraph, Docker, OpenTelemetry and others). The code will show *what* was built, but not *why* one option was chosen over another, or which requirement a tool serves. Without that record, decisions get re-argued, and it's hard to tell later whether a choice still holds when the requirements change.

## Decision

Every major architectural decision is recorded as a short decision record in `docs/adr/`, using the template in [README.md](README.md). [ARCHITECTURE.md](../ARCHITECTURE.md) describes the current system and links to these records.

A decision is "major" if reversing it would take more than a day's work, or if it adds a tool or service to the system.

## Alternatives considered

- **Only ARCHITECTURE.md.** Simpler, but the reasoning gets mixed into the description and is lost when the document is updated.
- **Decisions in commit messages or pull requests.** Hard to find later, and not reviewed as a set.

## Consequences

- Each new tool or service needs a short written justification tied to a spec requirement.
- Changing a decision means writing a new record that supersedes the old one, so the history stays visible.
