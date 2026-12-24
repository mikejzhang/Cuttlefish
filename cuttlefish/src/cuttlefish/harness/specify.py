"""`specify_graph`: write an acceptance test that fails on the original code (spec 7.3).

    model ⇄ tools  →  run_on_original  →  test fails for the right reason?  →  outcome
          ▲                  │ no, tries left
          └──────────────────┘

The model writes the test with the SPECIFY write policy (only the acceptance tests
folder is writable) and calls `finish` naming it. `run_on_original` then runs it
against the base commit, in plain code. It counts only if a test really ran and failed,
the same rule as verify's first check: a test that found nothing, crashed before
running or timed out says nothing about the bug. Otherwise the model sees what
happened and tries again, up to Specify's own try limit.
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
from cuttlefish.harness.stage import AcceptanceTestRun, Outcome, StageContext, StageState
from cuttlefish.harness.tools import format_test_run, truncate
from cuttlefish.sandbox import FrozenTest, TestRun, TestStatus, ToolError
from cuttlefish.target_app import InvalidPath, normalise_path
from cuttlefish.tracing import record_step

__all__ = ["RUN_ON_ORIGINAL", "STAGE", "fails_for_the_right_reason", "specify_graph"]

STAGE = "specify"
RUN_ON_ORIGINAL = "run_on_original"
OBSERVED_LIMIT = 2_000


def fails_for_the_right_reason(run: TestRun) -> bool:
    """A test ran and failed: not a pass, not a timeout, not a run with no failures."""
    return not run.passed and not run.timed_out and run.count(TestStatus.FAILED) > 0


async def run_on_original(state: StageState, runtime: Runtime[StageContext]) -> dict[str, Any]:
    context = runtime.context
    tries = state.get("tries", 0) + 1
    update: dict[str, Any] = {"tries": tries, "claim": None}
    claim = state.get("claim") or {"tool": "stopped", "input": {}}

    test: FrozenTest | None = None
    if claim["tool"] != "finish":
        observed = "No acceptance test was finished in that pass."
    else:
        test, observed = await _claimed_test(context, str(claim["input"].get("test_path", "")))

    if test is not None:
        async with context.sessions() as session, session.begin():
            with record_step(
                session,
                context.ticket_id,
                "acceptance_test_run",
                f"Ran {test.path} on the original code",
                Visibility.OWNER,
                {"path": test.path, "commit": context.copy.base_commit},
            ):
                run = await context.backend.run_acceptance_test(
                    context.copy, test, context.copy.base_commit
                )
        failed = fails_for_the_right_reason(run)
        observed = truncate(format_test_run(run), OBSERVED_LIMIT)
        tested = AcceptanceTestRun(
            path=test.path,
            content=test.content,
            sha256=test.sha256,
            failed_on_original=failed,
            observed=observed,
        )
        update["tested"] = [tested]
        if failed:
            update["outcome"] = Outcome(
                kind="test_fails_on_original",
                summary=f"{test.path} fails on the original code, as the report describes",
                test=tested,
            )
            return update

    if tries >= context.specify_try_limit:
        update["outcome"] = Outcome(
            kind="no_failing_test",
            summary=_no_failing_test(tries, [*state.get("tested", []), *update.get("tested", [])]),
        )
        return update
    feedback = (
        f"That did not give a test that fails on the original code (try {tries} of "
        f"{context.specify_try_limit}).\n\n{observed}\n\nWrite a test that reproduces the "
        "reported bug, so it fails on the current code, then call `finish` again."
    )
    return {**update, **new_pass(feedback)}


async def _claimed_test(context: StageContext, path: str) -> tuple[FrozenTest | None, str]:
    sandbox = context.require_sandbox()
    rules = sandbox.config.rules
    try:
        path = normalise_path(path)
    except InvalidPath as error:
        return None, f"`finish` named an invalid path: {error}"
    if not rules.in_acceptance_tests_dir(path):
        return None, f"{path} is not in {rules.acceptance_tests_dir}/"
    try:
        content = await sandbox.read_file(path)
    except ToolError as error:
        return None, f"`finish` named {path}, but it could not be read: {error}"
    return FrozenTest.of(path, content), ""


def _no_failing_test(tries: int, tested: list[AcceptanceTestRun]) -> str:
    lines = [f"No test that fails on the original code after {tries} tries."]
    for run in tested:
        lines.append(f"Tried {run['path']}: {run['observed'].splitlines()[0]}")
    return "\n".join(lines)


def again_or_end(state: StageState) -> str:
    return END if state.get("outcome") else MODEL


def specify_graph(
    checkpointer: BaseCheckpointSaver[str] | None = None,
) -> CompiledStateGraph[StageState, StageContext, StageState, StageState]:
    builder = StateGraph(StageState, context_schema=StageContext)
    add_loop(builder, stage=STAGE, after=RUN_ON_ORIGINAL)
    builder.add_node(RUN_ON_ORIGINAL, run_on_original)
    builder.add_edge(START, MODEL)
    builder.add_conditional_edges(RUN_ON_ORIGINAL, again_or_end, [MODEL, END])
    return builder.compile(checkpointer=checkpointer, name="specify_graph")
