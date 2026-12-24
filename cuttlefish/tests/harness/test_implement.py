"""`implement_graph` reaches every outcome with the fake model and fake sandbox, and its
checkpoints record the working copy's commit (task 2.2)."""

from decimal import Decimal

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.db.models import Ticket
from cuttlefish.harness.checkpoints import checkpoint_config, latest_state
from cuttlefish.harness.implement import CHECK_CLAIM, VERIFY, implement_graph
from cuttlefish.harness.loop import MODEL, TOOLS, user_message
from cuttlefish.harness.stage import StageContext, StageState, thread_id
from cuttlefish.sandbox import FULL_SUITE, FrozenTest, WorkingCopy, WritePolicy
from tests.harness.conftest import Contexts, invoke, reply, tool_use
from tests.harness.fakes import FakeBackend, verify_result

FROZEN = FrozenTest.of("e2e/cuttlefish/answer.spec.ts", "test('answer is 42', () => {});\n")
FIX = reply(tool_use("edit_file", path="src/app.ts", old="41", new="42"))
FINISH = reply(tool_use("finish", summary="The answer is 42 now"))
DETAIL = "This test asserts that the answer is 41, which is the reported bug."
ESCALATE = reply(
    tool_use("escalate_to_owner", kind="blocking_test", path="tests/app.test.ts", detail=DETAIL)
)


async def start(context: StageContext, copy: WorkingCopy, attempts: int = 0) -> StageState:
    return StageState(
        ticket_id=context.ticket_id,
        messages=[user_message("Fix the answer")],
        commit=await copy.head(),
        attempts=attempts,
    )


async def run(context: StageContext, copy: WorkingCopy) -> StageState:
    return await invoke(implement_graph(), await start(context, copy), context)


def outcome_kind(state: StageState) -> str:
    outcome = state.get("outcome")
    assert outcome is not None
    return outcome["kind"]


async def test_a_change_that_verifies_ends_the_stage(
    contexts: Contexts, backend: FakeBackend, working_copy: WorkingCopy
) -> None:
    async with contexts(WritePolicy.IMPLEMENT, [FIX, FINISH], frozen_test=FROZEN) as context:
        state = await run(context, working_copy)

    assert outcome_kind(state) == "verified"
    assert backend.calls.verified == [FROZEN]  # verify ran the frozen test
    assert state.get("attempts") == 0
    last_verify = state.get("last_verify")
    assert last_verify is not None
    assert last_verify["passed"] is True
    assert (working_copy.path / "src" / "app.ts").read_text() == "export const answer = 42;\n"
    assert state["commit"] == await working_copy.head()


async def test_a_failed_verify_is_an_attempt_and_the_model_carries_on(
    contexts: Contexts, backend: FakeBackend, working_copy: WorkingCopy
) -> None:
    backend.script.verify_results.append(verify_result(failing=[FULL_SUITE]))
    replies = [FIX, FINISH, FINISH]
    async with contexts(WritePolicy.IMPLEMENT, replies, frozen_test=FROZEN) as context:
        state = await run(context, working_copy)

    assert outcome_kind(state) == "verified"
    assert state.get("attempts") == 1
    assert len(backend.calls.verified) == 2
    feedback = [m["content"] for m in state["messages"] if isinstance(m["content"], str)]
    assert any("Verification failed (attempt 1 of 3)" in text for text in feedback)
    assert any("full_suite failed" in text for text in feedback)


async def test_verify_failing_on_the_last_attempt(
    contexts: Contexts, backend: FakeBackend, working_copy: WorkingCopy
) -> None:
    for _ in range(2):
        backend.script.verify_results.append(verify_result(protected=["tests/app.test.ts"]))
    replies = [FIX, FINISH, FINISH]
    async with contexts(
        WritePolicy.IMPLEMENT, replies, frozen_test=FROZEN, attempt_limit=2
    ) as context:
        state = await run(context, working_copy)

    assert outcome_kind(state) == "attempts_exhausted"
    assert state.get("attempts") == 2
    outcome = state.get("outcome")
    assert outcome is not None
    assert "protected paths changed: tests/app.test.ts" in outcome["summary"]


async def test_an_attempt_already_used_counts_toward_the_limit(
    contexts: Contexts, backend: FakeBackend, working_copy: WorkingCopy
) -> None:
    """The graph starts from the ticket's attempts, so it agrees with the lifecycle."""
    backend.script.verify_results.append(verify_result(failing=[FULL_SUITE]))
    async with contexts(
        WritePolicy.IMPLEMENT, [FIX, FINISH], frozen_test=FROZEN, attempt_limit=2
    ) as context:
        state = await invoke(implement_graph(), await start(context, working_copy, 1), context)
    assert outcome_kind(state) == "attempts_exhausted"


async def test_escalation_with_evidence_needs_the_owner(
    contexts: Contexts, backend: FakeBackend, working_copy: WorkingCopy
) -> None:
    async with contexts(WritePolicy.IMPLEMENT, [ESCALATE], frozen_test=FROZEN) as context:
        state = await run(context, working_copy)

    assert outcome_kind(state) == "needs_owner"
    outcome = state.get("outcome")
    assert outcome is not None
    assert outcome.get("evidence") == {
        "kind": "blocking_test",
        "path": "tests/app.test.ts",
        "detail": DETAIL,
    }
    assert backend.calls.verified == []  # no verify, no attempt used


async def test_escalation_without_evidence_is_refused_and_work_goes_on(
    contexts: Contexts, working_copy: WorkingCopy
) -> None:
    weak = reply(
        tool_use("escalate_to_owner", kind="config_change", path="src/app.ts", detail=DETAIL)
    )
    async with contexts(WritePolicy.IMPLEMENT, [weak, FIX, FINISH], frozen_test=FROZEN) as context:
        state = await run(context, working_copy)

    assert outcome_kind(state) == "verified"
    refusal = state["messages"][2]["content"][0]
    assert refusal["is_error"] is True
    assert refusal["content"].startswith("Not accepted: src/app.ts is not protected")


async def test_protected_files_cant_be_written(
    contexts: Contexts, working_copy: WorkingCopy
) -> None:
    weaken = reply(tool_use("write_file", path="tests/app.test.ts", content="// gone\n"))
    replies = [weaken, FIX, FINISH]
    async with contexts(WritePolicy.IMPLEMENT, replies, frozen_test=FROZEN) as context:
        state = await run(context, working_copy)

    assert state["messages"][2]["content"][0]["is_error"] is True
    assert "gone" not in (working_copy.path / "tests" / "app.test.ts").read_text()


async def test_running_out_of_budget_ends_the_stage(
    contexts: Contexts,
    session_factory: async_sessionmaker[AsyncSession],
    working_copy: WorkingCopy,
    ticket_id: int,
) -> None:
    async with session_factory() as session, session.begin():
        await session.execute(
            update(Ticket).where(Ticket.id == ticket_id).values(spend_limit_usd=Decimal("0"))
        )
    async with contexts(WritePolicy.IMPLEMENT, [FIX, FINISH], frozen_test=FROZEN) as context:
        state = await run(context, working_copy)
    assert outcome_kind(state) == "out_of_budget"


# --- Checkpoints -------------------------------------------------------------------------


async def test_each_checkpoint_records_the_working_copys_commit(
    contexts: Contexts, working_copy: WorkingCopy, checkpointer: AsyncPostgresSaver
) -> None:
    thread = thread_id(1, "implement", 1)
    graph = implement_graph(checkpointer)
    nodes: list[str] = []
    heads: list[tuple[str, str]] = []
    async with contexts(WritePolicy.IMPLEMENT, [FIX, FINISH], frozen_test=FROZEN) as context:
        async for update in graph.astream(  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
            await start(context, working_copy),
            checkpoint_config(thread),  # pyright: ignore[reportArgumentType]
            context=context,
            stream_mode="updates",
        ):
            nodes.extend(update)  # pyright: ignore[reportUnknownArgumentType]
            state = await latest_state(graph, thread)
            assert state is not None
            heads.append((state["commit"], await working_copy.head()))

    assert nodes == [MODEL, TOOLS, MODEL, TOOLS, CHECK_CLAIM, VERIFY]
    assert all(recorded == head for recorded, head in heads)
    assert heads[1][0] != working_copy.base_commit  # the fix was committed after its step


async def test_a_stopped_run_resumes_from_its_last_checkpoint(
    contexts: Contexts, working_copy: WorkingCopy, checkpointer: AsyncPostgresSaver
) -> None:
    """Stop after the fix is made (as pause or a crash would), then carry on from the
    checkpoint with a new graph: no model call is repeated."""
    thread = thread_id(1, "implement", 1)
    config = checkpoint_config(thread)
    async with contexts(WritePolicy.IMPLEMENT, [FIX, FINISH], frozen_test=FROZEN) as context:
        first = implement_graph(checkpointer)
        steps = 0
        async for _ in first.astream(  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
            await start(context, working_copy),
            config,
            context=context,
            stream_mode="updates",  # pyright: ignore[reportArgumentType]
        ):
            steps += 1
            if steps == 2:  # model, then tools (the fix): stop here
                break
        stopped = await latest_state(first, thread)
        assert stopped is not None
        assert stopped.get("outcome") is None

        # Something changes the working copy after the checkpoint; resume puts it back.
        (working_copy.path / "src" / "app.ts").write_text("half-done\n")
        await context.require_sandbox().reset_to(stopped["commit"])

        resumed = implement_graph(checkpointer)
        final = await invoke(resumed, None, context, config)
        fake = context.gateway._client  # pyright: ignore[reportPrivateUsage]

    assert outcome_kind(final) == "verified"
    assert len(fake.calls) == 2  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType, reportUnknownArgumentType]
    assert (working_copy.path / "src" / "app.ts").read_text() == "export const answer = 42;\n"
