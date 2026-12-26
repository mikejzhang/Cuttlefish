"""The `model ⇄ tools` loop, written once and used by both stage graphs (ADR-0005).

`add_loop()` adds two nodes to a stage graph:

- **model**: one model call through the gateway with the conversation so far. If the
  gateway refuses it for the budget, the run ends with an `out_of_budget` outcome.
- **tools**: runs every tool the model asked for and appends all the results in one
  user message. After a step that may have changed files it commits the working copy
  and records the commit in the state, so every checkpoint names the files that go
  with it (ARCHITECTURE.md 4.3).

The loop goes round until the model calls `finish` or `escalate_to_owner`, stops
without calling a tool twice in a row, hits the output limit twice in a row, or uses
up the turn limit; then it hands over to the stage's next node with a claim saying how
the pass ended. Code checks the claim there; the model never decides that work is done.

How a real model stops matters:

- **`max_tokens`**: the reply was cut off, so its tool calls may be incomplete. None
  is run; each gets an error result asking for smaller steps. The reply itself stays
  in the conversation unchanged: the history is only ever appended to, as thinking
  blocks require.
- **`refusal`**, or a conversation too long for the context window: the run can't go
  on, so it ends with a `model_stopped` outcome (the ticket fails, and the owner may
  retry it).

Every call asks for the stage's effort and caches the conversation so far: the tools
and system blocks are the same on every turn, and each turn adds to the end.

Nodes are separate graph nodes, not a compiled subgraph, so each step is checkpointed
at the top level, where the worker checks pause and cancel between nodes (4.4).
"""

# LangGraph ships without type information, so its builder calls look partly unknown.
# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false

from typing import Any, cast

from anthropic.types import Message
from langgraph.graph import END, StateGraph
from langgraph.runtime import Runtime

from cuttlefish.db.models import Visibility
from cuttlefish.gateway import BudgetExceeded, ContextTooLong, ModelRequest
from cuttlefish.harness.stage import Outcome, StageContext, StageState
from cuttlefish.harness.tools import (
    FILE_CHANGING_TOOLS,
    Claim,
    run_tool,
    tool_definitions,
    tool_input_json,
)
from cuttlefish.tracing import get_tracer, record_step

__all__ = ["MODEL", "TOOLS", "add_loop", "new_pass", "user_message"]

MODEL = "model"
TOOLS = "tools"

NO_TOOL = (
    "You didn't call a tool. Work only through the tools, and call `finish` when you are done."
)
CUT_OFF = (
    "Your reply hit the output limit and was cut off, so this call was not run. Take "
    "smaller steps: edit_file rather than rewriting a whole file, and shorter files."
)
CUT_OFF_LIMIT = 2  # cut-off replies in a row that end the pass


def user_message(text: str) -> dict[str, Any]:
    return {"role": "user", "content": text}


def new_pass(feedback: str) -> dict[str, Any]:
    """The state update that starts another pass of the loop with `feedback`."""
    return {"messages": [user_message(feedback)], "turns": 0, "claim": None}


def add_loop(builder: StateGraph[StageState, StageContext], *, stage: str, after: str) -> None:
    """Add the loop's nodes to `builder`. It starts at `MODEL`; when a pass ends it goes
    to `after`, which reads the state's `claim`."""

    async def model(state: StageState, runtime: Runtime[StageContext]) -> dict[str, Any]:
        context = runtime.context
        request = ModelRequest(
            messages=state["messages"],  # pyright: ignore[reportArgumentType]  (native dicts)
            system=context.system,
            tools=tool_definitions(context.require_sandbox().policy),
            effort=context.effort,
            cache=True,
        )
        with get_tracer().start_as_current_span(f"node {MODEL}"):
            try:
                message = await context.gateway.call(context.ticket_id, stage, request)
            except BudgetExceeded as refused:
                outcome = Outcome(
                    kind="out_of_budget",
                    summary=(
                        f"Stopped before a model call that could exceed the spend limit "
                        f"(${refused.spent} spent of ${refused.limit})."
                    ),
                    detail={
                        "spent_usd": str(refused.spent),
                        "limit_usd": str(refused.limit),
                        "worst_case_usd": str(refused.worst_case),
                    },
                )
                return {"outcome": outcome}
            except ContextTooLong as refused:
                summary = (
                    f"Stopped: the conversation grew to {refused.input_tokens} tokens, too "
                    "long for the model's context window."
                )
                detail = {
                    "stop_reason": "context_too_long",
                    "input_tokens": refused.input_tokens,
                    "max_tokens": refused.max_tokens,
                }
                return {"outcome": Outcome(kind="model_stopped", summary=summary, detail=detail)}
        await _record_text(context, message)
        update: dict[str, Any] = {
            "messages": [{"role": "assistant", "content": _content(message)}],
            "turns": state.get("turns", 0) + 1,
            "cut_off": state.get("cut_off", 0) + 1 if message.stop_reason == "max_tokens" else 0,
        }
        stopped = _model_stopped(message)
        if stopped is not None:
            update["outcome"] = stopped
        return update

    async def tools(state: StageState, runtime: Runtime[StageContext]) -> dict[str, Any]:
        context = runtime.context
        calls = [block for block in state["messages"][-1]["content"] if _is_tool_use(block)]
        turns = state.get("turns", 0)
        if state.get("cut_off", 0):
            update = _cut_off(calls, state.get("cut_off", 0))
        elif not calls:
            update: dict[str, Any] = {"messages": [user_message(NO_TOOL)], **_stopped_twice(state)}
        else:
            update = await _run_tools(context, stage, calls, turns)
        if not update.get("claim") and turns >= context.turn_limit:
            update["claim"] = Claim(tool="turn_limit", input={"turns": turns})
        return update

    def after_model(state: StageState) -> str:
        return END if state.get("outcome") else TOOLS

    def after_tools(state: StageState) -> str:
        return after if state.get("claim") else MODEL

    builder.add_node(MODEL, model)
    builder.add_node(TOOLS, tools)
    builder.add_conditional_edges(MODEL, after_model, [TOOLS, END])
    builder.add_conditional_edges(TOOLS, after_tools, [MODEL, after])


async def _run_tools(
    context: StageContext, stage: str, calls: list[dict[str, Any]], turns: int
) -> dict[str, Any]:
    """Run every tool call of one model turn; commit if any may have changed files."""
    sandbox = context.require_sandbox()
    results: list[dict[str, Any]] = []
    claim: Claim | None = None
    changed = False
    with get_tracer().start_as_current_span(f"node {TOOLS}"):
        for call in calls:
            name, tool_input = str(call["name"]), dict(call.get("input") or {})
            async with context.sessions() as session, session.begin():
                with record_step(
                    session,
                    context.ticket_id,
                    "tool_run",
                    f"{name} {_describe_input(tool_input)}".strip(),
                    Visibility.OWNER,
                    {"stage": stage, "tool": name, "input": tool_input_json(tool_input)},
                ):
                    result = await run_tool(sandbox, name, tool_input, context.limits)
            results.append(
                {
                    "type": "tool_result",
                    "tool_use_id": call["id"],
                    "content": result.content,
                    "is_error": result.is_error,
                }
            )
            changed = changed or name in FILE_CHANGING_TOOLS
            claim = claim or result.claim
        update: dict[str, Any] = {"messages": [{"role": "user", "content": results}]}
        if changed:
            names = ", ".join(sorted({str(call["name"]) for call in calls}))
            commit = await sandbox.commit(f"{stage}, turn {turns}: {names}")
            if commit is not None:
                update["commit"] = commit
    if claim is not None:
        update["claim"] = claim
    return update


def _model_stopped(message: Message) -> Outcome | None:
    """The outcome for a reply the run can't continue from, or None."""
    detail: dict[str, Any] = {"stop_reason": message.stop_reason}
    match message.stop_reason:
        case "refusal":
            details = message.stop_details
            category = details.category if details and details.category else None
            explanation = f" {details.explanation}" if details and details.explanation else ""
            summary = (
                f"Stopped: the model declined to continue ({category or 'no category'})."
                f"{explanation}"
            )
            detail["refusal_category"] = category
        case "model_context_window_exceeded":
            summary = "Stopped: the conversation filled the model's context window."
        case _:
            return None
    return Outcome(kind="model_stopped", summary=summary, detail=detail)


def _cut_off(calls: list[dict[str, Any]], times: int) -> dict[str, Any]:
    """After a reply cut off by the output limit: run none of its calls, which may be
    incomplete, and say why. Every tool call still needs its result."""
    if calls:
        content: str | list[dict[str, Any]] = [
            {"type": "tool_result", "tool_use_id": call["id"], "content": CUT_OFF, "is_error": True}
            for call in calls
        ]
    else:
        content = CUT_OFF.replace("so this call was not run", "so nothing was done")
    update: dict[str, Any] = {"messages": [{"role": "user", "content": content}]}
    if times >= CUT_OFF_LIMIT:
        update["claim"] = Claim(tool="stopped", input={"reason": "output limit"})
    return update


def _stopped_twice(state: StageState) -> dict[str, Any]:
    """A model that answers without a tool twice running has stopped: end the pass."""
    previous = state["messages"][-2] if len(state["messages"]) >= 2 else None
    if previous is not None and previous.get("content") == NO_TOOL:
        return {"claim": Claim(tool="stopped", input={"reason": "no tool call"})}
    return {}


def _content(message: Message) -> list[dict[str, Any]]:
    # Every block goes back unchanged, thinking blocks included, as the API requires.
    return [block.to_dict() for block in message.content]


def _is_tool_use(block: object) -> bool:
    return isinstance(block, dict) and cast(dict[str, Any], block).get("type") == "tool_use"


async def _record_text(context: StageContext, message: Message) -> None:
    text = "\n".join(block.text for block in message.content if block.type == "text").strip()
    if not text:
        return
    async with context.sessions() as session, session.begin():
        with record_step(session, context.ticket_id, "agent_message", text, Visibility.OWNER):
            pass


def _describe_input(tool_input: dict[str, Any]) -> str:
    for key in ("path", "command", "pattern", "test_path", "kind", "summary"):
        if tool_input.get(key):
            return str(tool_input[key])[:200]
    return ""
