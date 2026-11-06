# ADR-0004: Two layers: our own lifecycle state machine, LangGraph inside agent stages

- **Status:** Accepted
- **Date:** 2026-11-06

## Context

Cuttlefish has two kinds of control flow:

- **The ticket lifecycle** (section 8): about 20 states, owner overrides, cancellation, rejections, and waits measured in days. People query it ("all tickets in *Preview ready*") and act on it.
- **The agent stages** (7.3–7.5): inside *Specifying* and *Implementing ⇄ Verifying*, a model works in a loop of model calls and tool runs, with fixed checks and limits around it. A single stage can take dozens of steps.

The spec requires both to survive a restart (section 8). Saving only the ticket state would lose a whole stage's work on a crash (tens of model calls). The agent stages need saving after every step.

The spec also requires that the lifecycle contain no request-type-specific logic (section 10, *Ready for features*), and that the model's judgment is never enough to accept a change (7.5).

## Decision

- **Outer layer: our own state machine in Postgres.** One module holds the allowed transitions from section 8 as a table, and one function performs every transition, in a transaction with its history and timeline rows.
- **Inner layer: LangGraph**, one graph per agent stage (`specify_graph`, `implement_graph`), checkpointed to Postgres after every node.
- **The boundary:** a stage run ends with one outcome, and the worker turns it into one lifecycle transition. LangGraph never writes ticket state.
- Verification, limits and the *Needs owner* evidence check are plain code inside the graphs: nodes and edge conditions, not model calls.
- Each ticket's working copy is committed after every step that changes files, and each checkpoint records that commit, so files and agent memory always match after a resume.

## Alternatives considered

- **LangGraph for the whole lifecycle**, using its interrupts for human decisions. Possible, but ticket state would live inside checkpoints, which are awkward to query, override or migrate, and are meant for runs lasting minutes, not weeks of approval and preview waits.
- **No LangGraph: a hand-written loop with our own per-step saving.** Entirely workable (roughly 100 lines for saving and resume). Set aside because LangGraph provides per-step checkpointing, resume, replay from earlier checkpoints, streaming of steps and a graph structure for the workflow around the agent loop. It is also a widely used tool, which is part of this project's purpose. The agent loop itself is still ours ([ADR-0005](0005-own-agent-harness.md)).
- **A workflow engine (Temporal, Prefect).** Built for durable workflows, but a large extra service for one worker on one machine.

## Consequences

- Ticket state is simple to query and test: the transition table can be checked against section 8 directly.
- Two kinds of saved state exist, so the rule "LangGraph never writes ticket state" must be kept.
- A crash repeats at most one step.
- Pause and cancel are checked between nodes, so they take effect after the current step (7.9).
- Adding feature requests adds a state (*Awaiting scope approval*) and possibly a scope-gate graph, without changing the existing graphs.
