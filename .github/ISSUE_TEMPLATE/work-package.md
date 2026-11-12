---
name: Work package
about: One Claude Code session's work within a milestone (see docs/PLAN.md, "How work is organised")
title: "M?: "
labels: work package
---

## Goal

What this work package delivers and why, in one paragraph.

## Read first

Spec, architecture and ADR sections the session needs, for example: SPEC 7.4, 8 · ARCHITECTURE 4.1, 7 · ADR-0003.

## Owns (may change)

The paths this package may change. Shared files (`pyproject.toml`, `uv.lock`, CLAUDE.md Commands) follow the rules in docs/PLAN.md.

## Must not touch

Paths owned by other work packages in this milestone, and anything else out of bounds.

## Interfaces

What this package provides to other packages, or uses from them: exact names, signatures and behaviour. Changing one needs the owner's agreement.

## Tasks

Work through these in order and tick them off. ⇒ marks a pull request.

- [ ] …
- [ ] … ⇒ PR 1

## Done when

- [ ] …

## Out of scope

Things that look related but belong to another package or a later milestone.
