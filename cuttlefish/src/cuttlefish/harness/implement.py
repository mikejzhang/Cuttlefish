"""`implement_graph`: change application code until verification passes (spec 7.4, 7.5).

    model ⇄ tools  →  check_claim  →  verify (4 checks, plain code)  →  all pass?  →  outcome
          ▲              │ escalated                │ no, attempts left
          │              └──→ needs owner           │
          └─────────────────────────────────────────┘

The model changes code with the IMPLEMENT write policy and calls `finish`. `verify`
runs the four checks of 7.5 and the protected-path diff, with no model call: only the
checks decide (ARCHITECTURE.md 1). A failed verify is one attempt; while attempts
remain, the model sees the failed checks and carries on in the same conversation.

`escalate_to_owner` reaches `check_claim` only once its evidence has been accepted (the
tool checks it), and ends the run as *Needs owner* (7.4a).

The worker makes the lifecycle transitions at the verify boundary: *Implementing →
Verifying* before `verify` runs, and *Verifying → Implementing*, *Failed* or *Preview
ready* after it. The attempt count here mirrors the ticket's, so the edge after verify
agrees with the lifecycle's rule (`rules.py`: another attempt only if one remains).
"""

# LangGraph ships without type information, so its builder calls look partly unknown.
# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false

from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime

from cuttlefish.db.models import Visibility
from cuttlefish.harness.loop import MODEL, add_loop, new_pass
from cuttlefish.harness.stage import Outcome, StageContext, StageState
from cuttlefish.sandbox import VerifyResult
from cuttlefish.tracing import record_step

__all__ = ["CHECK_CLAIM", "STAGE", "VERIFY", "describe_evidence", "implement_graph"]

STAGE = "implement"
CHECK_CLAIM = "check_claim"
VERIFY = "verify"


async def check_claim(state: StageState, runtime: Runtime[StageContext]) -> dict[str, Any]:
    claim = state.get("claim")
    if claim is not None and claim["tool"] == "escalate_to_owner":
        evidence = dict(claim["input"])
        return {
            "outcome": Outcome(
                kind="needs_owner", summary=describe_evidence(evidence), evidence=evidence
            )
        }
    return {}


async def verify(state: StageState, runtime: Runtime[StageContext]) -> dict[str, Any]:
    context = runtime.context
    if context.frozen_test is None:
        raise RuntimeError("Implement needs the ticket's frozen acceptance test")
    attempts = state.get("attempts", 0)
    async with context.sessions() as session, session.begin():
        with record_step(
            session,
            context.ticket_id,
            "verify_started",
            f"Verifying attempt {attempts + 1}",
            Visibility.OWNER,
            {"attempt": attempts + 1, "commit": state["commit"]},
        ):
            result = await context.backend.verify(context.copy, context.frozen_test)
    update: dict[str, Any] = {"last_verify": _summary(result), "claim": None}

    if result.passed:
        update["outcome"] = Outcome(kind="verified", summary="All four checks passed.")
        return update
    attempts += 1
    update["attempts"] = attempts
    if attempts >= context.attempt_limit:
        update["outcome"] = Outcome(
            kind="attempts_exhausted",
            summary=f"Verification failed on the last attempt ({attempts} of "
            f"{context.attempt_limit}): {_failures(result)}",
            detail={
                "attempts": attempts,
                "attempt_limit": context.attempt_limit,
                "failed_checks": [check.name for check in result.checks if not check.passed],
                "protected_paths_changed": list(result.protected_paths_changed),
            },
        )
        return update
    feedback = (
        f"Verification failed (attempt {attempts} of {context.attempt_limit}).\n\n"
        f"{_details(result)}\n\nFix the code so every check passes, then call `finish` again."
    )
    return {**update, **new_pass(feedback)}


# What blocks the fix, as the owner reads it (spec 7.4a).
_BLOCKERS = {
    "blocking_test": "An existing test asserts the buggy behaviour",
    "schema_change": "The fix needs a database schema change",
    "config_change": "The fix needs a configuration change",
}


def describe_evidence(evidence: dict[str, Any]) -> str:
    """Accepted *Needs owner* evidence as one readable line, for the owner only."""
    blocker = _BLOCKERS.get(str(evidence["kind"]), str(evidence["kind"]))
    return f"{blocker}: {evidence['path']}. {evidence['detail']}"


def _summary(result: VerifyResult) -> dict[str, Any]:
    return {
        "passed": result.passed,
        "checks": [
            {"name": check.name, "passed": check.passed, "output": check.output}
            for check in result.checks
        ],
        "protected_paths_changed": list(result.protected_paths_changed),
    }


def _failures(result: VerifyResult) -> str:
    failed = [check.name for check in result.checks if not check.passed]
    if result.protected_paths_changed:
        failed.append("protected paths changed: " + ", ".join(result.protected_paths_changed))
    return "; ".join(failed)


def _details(result: VerifyResult) -> str:
    parts = [f"{check.name} failed:\n{check.output}" for check in result.checks if not check.passed]
    if result.protected_paths_changed:
        parts.append(
            "These protected paths differ from the original and must be put back: "
            + ", ".join(result.protected_paths_changed)
        )
    return "\n\n".join(parts)


def _verify_or_end(state: StageState) -> str:
    return END if state.get("outcome") else VERIFY


def _again_or_end(state: StageState) -> str:
    return END if state.get("outcome") else MODEL


def implement_graph(
    checkpointer: BaseCheckpointSaver[str] | None = None,
) -> CompiledStateGraph[StageState, StageContext, StageState, StageState]:
    builder = StateGraph(StageState, context_schema=StageContext)
    add_loop(builder, stage=STAGE, after=CHECK_CLAIM)
    builder.add_node(CHECK_CLAIM, check_claim)
    builder.add_node(VERIFY, verify)
    builder.add_edge(START, MODEL)
    builder.add_conditional_edges(CHECK_CLAIM, _verify_or_end, [VERIFY, END])
    builder.add_conditional_edges(VERIFY, _again_or_end, [MODEL, END])
    return builder.compile(checkpointer=checkpointer, name="implement_graph")
