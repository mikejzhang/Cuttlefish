# ADR-0005: Our own agent harness on the Anthropic SDK

- **Status:** Accepted
- **Date:** 2026-11-06

## Context

The Specify and Implement stages are agents: a model in a loop, asking for tools (read, edit, run tests) and seeing the results. The code that runs that loop is the **harness**. Cuttlefish's harness has requirements an off-the-shelf one doesn't meet by default:

- every tool runs inside the ticket's Docker sandbox, which has no network (section 9),
- write access depends on the stage, and tests, CI, secrets and Cuttlefish are never writable (7.4),
- every model call checks the remaining budget first and records its cost as soon as it returns (section 8, 13.3),
- every step is checkpointed and traced ([ADR-0004](0004-two-layer-orchestration.md), [ADR-0007](0007-opentelemetry-tracing.md)),
- the evaluation's control must go through the same cost accounting (section 10).

## Decision

- **We build our own harness**: the `model ⇄ tools` loop as a reusable LangGraph subgraph, with our own tools, written once and used by both agent stages with different prompts and permissions.
- **Model calls use the Anthropic SDK directly**, not LangChain's model wrappers.
- **All model calls go through one gateway** that checks the budget (using the call's worst-case cost), calls the model, records a `model_calls` row immediately, and emits a trace span.
- **Conversations are kept in Anthropic's native message format** inside the LangGraph state, with a plain "append" rule, rather than LangChain's message types.
- The gateway accepts a **scripted fake model**, so the harness and graphs are tested without API calls.

## Alternatives considered

- **The Claude Agent SDK** (the harness behind Claude Code, as a library). Gives a strong coding agent quickly. Set aside because its tools would have to be constrained to run inside our sandbox with our path rules and per-call spend records, which is most of the harness work anyway, and because building the loop is a core skill this project is meant to demonstrate.
- **LangChain** (model wrappers, tool abstractions, prebuilt agents). Its main benefit, switching between model providers, isn't needed: v1 uses Claude only. Calling the SDK directly gives exact token usage per call and access to features such as prompt caching as soon as they exist, with one fewer layer to debug.
- **LangGraph's prebuilt agent and LangChain message types.** Less code, but ties token accounting and caching to the conversion layer.

## Consequences

- We write and maintain the tool definitions, the loop and the gateway (a few hundred lines), and understand every part of it.
- Switching model provider later means changing the gateway, which is the only place that calls the SDK.
- LangGraph's helpers that expect LangChain messages (such as `add_messages` and the prebuilt tool node) aren't used.
- Context management (truncating tool output, caching the stable start of the conversation, possibly summarising old turns) is our responsibility.
