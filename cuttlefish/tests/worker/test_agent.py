"""The agent loop (task 2.3): each outcome becomes one transition, the frozen test is
saved with it, and pause and cancel stop a run after its current step."""

from decimal import Decimal

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.db.models import AcceptanceTest, ModelCall, OwnerSettings, Ticket
from cuttlefish.harness.checkpoints import checkpoint_config
from cuttlefish.harness.implement import implement_graph
from cuttlefish.harness.loop import TOOLS
from cuttlefish.harness.specify import specify_graph
from cuttlefish.harness.stage import thread_id
from cuttlefish.lifecycle.queue import enqueue
from cuttlefish.lifecycle.states import Actor, Stage, State
from cuttlefish.lifecycle.transitions import transition
from cuttlefish.sandbox import FULL_SUITE, TestTarget, open_working_copy
from cuttlefish.worker import agent
from cuttlefish.worker.agent import IMPLEMENT, SPECIFY, WorkerDeps, agent_step, run_number
from tests.harness.conftest import reply, tool_use
from tests.harness.fakes import FakeBackend, make_test_run, verify_result
from tests.lifecycle.helpers import history, new_ticket
from tests.worker.conftest import MakeDeps

S = State
TEST_PATH = "e2e/cuttlefish/answer.spec.ts"
WRITE_TEST = reply(tool_use("write_file", path=TEST_PATH, content="test('42', () => {});\n"))
FINISH_TEST = reply(tool_use("finish", test_path=TEST_PATH, summary="Reproduces it"))
FIX = reply(tool_use("edit_file", path="src/app.ts", old="41", new="42"))
FINISH_FIX = reply(tool_use("finish", summary="Fixed"))
SPECIFY_REPLIES = [WRITE_TEST, FINISH_TEST]
DETAIL = "This test asserts that the answer is 41, which is the reported bug."


@pytest.fixture
async def queued(session_factory: async_sessionmaker[AsyncSession]) -> int:
    """A ticket triaged actionable and waiting for Specify."""
    async with session_factory() as session, session.begin():
        ticket = await new_ticket(session)
        ticket = await transition(session, ticket, S.TRIAGING, "Triage", Actor.SYSTEM)
        ticket = await enqueue(session, ticket, Stage.SPECIFY, "Actionable", Actor.SYSTEM)
    assert ticket.id == 1  # the working copy belongs to ticket 1
    return ticket.id


async def ticket(sessions: async_sessionmaker[AsyncSession], ticket_id: int) -> Ticket:
    async with sessions() as session:
        return await session.get_one(Ticket, ticket_id)


async def saved_tests(
    sessions: async_sessionmaker[AsyncSession], ticket_id: int
) -> list[AcceptanceTest]:
    async with sessions() as session:
        query = select(AcceptanceTest).where(AcceptanceTest.ticket_id == ticket_id)
        return list(await session.scalars(query.order_by(AcceptanceTest.version)))


async def set_owner(sessions: async_sessionmaker[AsyncSession], **values: object) -> None:
    async with sessions() as session, session.begin():
        await session.execute(update(OwnerSettings).values(**values))


async def states(sessions: async_sessionmaker[AsyncSession], ticket_id: int) -> list[State]:
    async with sessions() as session:
        return [to for _, to in await history(session, ticket_id)]


async def test_a_ticket_goes_from_queued_to_preview_ready(
    make_deps: MakeDeps, session_factory: async_sessionmaker[AsyncSession], queued: int
) -> None:
    deps, _ = make_deps({"specify": SPECIFY_REPLIES, "implement": [FIX, FINISH_FIX]})

    assert await agent_step(deps)  # Specify
    specified = await ticket(session_factory, queued)
    assert specified.state is S.IMPLEMENTING
    copy = await open_working_copy(queued)
    assert specified.base_commit == copy.base_commit
    [frozen] = await saved_tests(session_factory, queued)
    assert (frozen.version, frozen.path, frozen.frozen, frozen.failed_on_original) == (
        1,
        TEST_PATH,
        True,
        True,
    )

    assert await agent_step(deps)  # Implement and verify
    assert (await ticket(session_factory, queued)).state is S.PREVIEW_READY
    assert await states(session_factory, queued) == [
        S.RECEIVED,
        S.TRIAGING,
        S.QUEUED,
        S.SPECIFYING,
        S.IMPLEMENTING,
        S.VERIFYING,
        S.PREVIEW_READY,
    ]
    assert (copy.path / "src" / "app.ts").read_text() == "export const answer = 42;\n"
    assert not await agent_step(deps)  # nothing left to do


async def test_the_stage_sandbox_is_stopped_while_verify_runs(
    make_deps: MakeDeps, backend: FakeBackend, queued: int
) -> None:
    """Verify cleans the working copy and starts its own sandboxes; the Implement
    sandbox, with its node_modules volume mounted in that copy, must not be running.
    After a failed verify the loop starts the sandbox again."""
    backend.script.verify_results.append(verify_result(failing=[FULL_SUITE]))
    deps, _ = make_deps({"specify": SPECIFY_REPLIES, "implement": [FIX, FINISH_FIX, FINISH_FIX]})

    await agent_step(deps)
    await agent_step(deps)

    assert backend.calls.sandboxes_open_during_verify == [0, 0]
    assert backend.open_sandboxes == 0  # and none is left running afterwards


async def test_a_failed_verify_goes_back_to_implementing_in_the_same_run(
    make_deps: MakeDeps,
    session_factory: async_sessionmaker[AsyncSession],
    backend: FakeBackend,
    queued: int,
) -> None:
    backend.script.verify_results.append(verify_result(failing=[FULL_SUITE]))
    deps, _ = make_deps({"specify": SPECIFY_REPLIES, "implement": [FIX, FINISH_FIX, FINISH_FIX]})

    await agent_step(deps)
    await agent_step(deps)

    final = await ticket(session_factory, queued)
    assert (final.state, final.attempts) == (S.PREVIEW_READY, 1)
    assert (await states(session_factory, queued))[4:] == [
        S.IMPLEMENTING,
        S.VERIFYING,
        S.IMPLEMENTING,
        S.VERIFYING,
        S.PREVIEW_READY,
    ]
    async with session_factory() as session:
        assert await run_number(session, queued, IMPLEMENT) == 1  # one run, two attempts


async def test_verify_failing_on_the_last_attempt_fails_the_ticket(
    make_deps: MakeDeps,
    session_factory: async_sessionmaker[AsyncSession],
    backend: FakeBackend,
    queued: int,
) -> None:
    await set_owner(session_factory, attempt_limit=2)
    for _ in range(2):
        backend.script.verify_results.append(verify_result(failing=[FULL_SUITE]))
    deps, _ = make_deps({"specify": SPECIFY_REPLIES, "implement": [FIX, FINISH_FIX, FINISH_FIX]})

    await agent_step(deps)
    await agent_step(deps)

    final = await ticket(session_factory, queued)
    assert (final.state, final.attempts) == (S.FAILED, 2)


async def test_no_failing_test_needs_more_info(
    make_deps: MakeDeps,
    session_factory: async_sessionmaker[AsyncSession],
    backend: FakeBackend,
    queued: int,
) -> None:
    backend.script.acceptance_runs.append(make_test_run(TestTarget.file(TEST_PATH), passed=1))
    deps, _ = make_deps({"specify": SPECIFY_REPLIES}, specify_try_limit=1)

    await agent_step(deps)

    assert (await ticket(session_factory, queued)).state is S.NEEDS_MORE_INFO
    [tried] = await saved_tests(session_factory, queued)
    assert (tried.frozen, tried.failed_on_original) == (False, False)


async def test_escalation_with_evidence_needs_the_owner(
    make_deps: MakeDeps, session_factory: async_sessionmaker[AsyncSession], queued: int
) -> None:
    escalate = reply(
        tool_use("escalate_to_owner", kind="blocking_test", path="tests/app.test.ts", detail=DETAIL)
    )
    deps, _ = make_deps({"specify": SPECIFY_REPLIES, "implement": [escalate]})

    await agent_step(deps)
    await agent_step(deps)

    assert (await ticket(session_factory, queued)).state is S.NEEDS_OWNER


@pytest.mark.parametrize(
    ("stage", "failed_from"), [("specify", S.SPECIFYING), ("implement", S.IMPLEMENTING)]
)
async def test_running_out_of_budget_fails_the_ticket(
    make_deps: MakeDeps,
    session_factory: async_sessionmaker[AsyncSession],
    queued: int,
    stage: str,
    failed_from: State,
) -> None:
    deps, _ = make_deps({"specify": SPECIFY_REPLIES, "implement": [FIX, FINISH_FIX]})
    if stage == "implement":
        await agent_step(deps)  # Specify first, with money left
    async with session_factory() as session, session.begin():
        await session.execute(update(Ticket).values(spend_limit_usd=Decimal("0")))

    await agent_step(deps)

    final_states = await states(session_factory, queued)
    assert final_states[-2:] == [failed_from, S.FAILED]


async def test_the_frozen_test_is_saved_only_with_its_transition(
    make_deps: MakeDeps,
    session_factory: async_sessionmaker[AsyncSession],
    queued: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def refuse(*args: object, **kwargs: object) -> None:
        raise RuntimeError("the transition failed")

    deps, _ = make_deps({"specify": SPECIFY_REPLIES})
    monkeypatch.setattr(agent, "transition", refuse)
    with pytest.raises(RuntimeError, match="the transition failed"):
        await agent_step(deps)

    assert await saved_tests(session_factory, queued) == []
    assert (await ticket(session_factory, queued)).state is S.SPECIFYING


async def test_run_numbers(
    make_deps: MakeDeps, session_factory: async_sessionmaker[AsyncSession], queued: int
) -> None:
    deps, _ = make_deps({"specify": SPECIFY_REPLIES})
    await agent_step(deps)
    async with session_factory() as session:
        assert await run_number(session, queued, SPECIFY) == 1
        assert await run_number(session, queued, IMPLEMENT) == 1  # entered from Specifying


# --- Pause and cancel (spec 7.9) ---------------------------------------------------------


async def test_pausing_stops_after_the_current_step_and_unpausing_resumes(
    make_deps: MakeDeps, session_factory: async_sessionmaker[AsyncSession], queued: int
) -> None:
    async def pause() -> None:
        await set_owner(session_factory, paused=True)

    deps, fake = make_deps({"specify": SPECIFY_REPLIES}, hook_at=1, hook=pause)

    assert await agent_step(deps)  # paused while the first model call was in flight
    assert (await ticket(session_factory, queued)).state is S.SPECIFYING
    assert len(fake.calls) == 1
    thread = checkpoint_config(thread_id(queued, "specify", 1))
    snapshot = await specify_graph(deps.checkpointer).aget_state(thread)
    assert tuple(snapshot.next) == (TOOLS,)  # stopped after the model step, before tools
    assert not await agent_step(deps)  # nothing happens while paused

    await set_owner(session_factory, paused=False)
    assert await agent_step(deps)
    assert (await ticket(session_factory, queued)).state is S.IMPLEMENTING
    assert len(fake.calls) == 2  # resumed from the checkpoint: no step repeated


async def test_cancelling_stops_the_run_after_the_current_step(
    make_deps: MakeDeps, session_factory: async_sessionmaker[AsyncSession], queued: int
) -> None:
    async def cancel() -> None:
        async with session_factory() as session, session.begin():
            ticket = await session.get_one(Ticket, queued)
            await transition(session, ticket, S.CANCELLED, "Not needed", Actor.OWNER)

    deps, fake = make_deps(
        {"specify": SPECIFY_REPLIES, "implement": [FIX, FINISH_FIX]}, hook_at=1, hook=cancel
    )
    await agent_step(deps)

    assert (await ticket(session_factory, queued)).state is S.CANCELLED
    assert len(fake.calls) == 1
    assert (await states(session_factory, queued))[-2:] == [S.SPECIFYING, S.CANCELLED]
    assert not await agent_step(deps)


async def test_a_verify_interrupted_by_a_restart_still_counts(
    make_deps: MakeDeps,
    session_factory: async_sessionmaker[AsyncSession],
    backend: FakeBackend,
    queued: int,
) -> None:
    """Verify ran and failed, but the worker stopped before moving the ticket back to
    Implementing: the next run makes that transition before carrying on."""
    backend.script.verify_results.append(verify_result(failing=[FULL_SUITE]))
    deps, _ = make_deps({"specify": SPECIFY_REPLIES, "implement": [FIX, FINISH_FIX, FINISH_FIX]})
    await agent_step(deps)

    original = agent._after_verify  # pyright: ignore[reportPrivateUsage]
    calls = 0

    async def crash_once(*args: object) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("worker killed")
        await original(*args)  # pyright: ignore[reportArgumentType]

    agent._after_verify = crash_once  # pyright: ignore[reportPrivateUsage]
    try:
        with pytest.raises(RuntimeError, match="worker killed"):
            await agent_step(deps)
        assert (await ticket(session_factory, queued)).state is S.VERIFYING
        await agent_step(deps)
    finally:
        agent._after_verify = original  # pyright: ignore[reportPrivateUsage]

    final = await ticket(session_factory, queued)
    assert (final.state, final.attempts) == (S.PREVIEW_READY, 1)


async def test_nothing_to_do(
    make_deps: MakeDeps, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    deps, _ = make_deps({})
    assert not await agent_step(deps)
    async with session_factory() as session:
        assert list(await session.scalars(select(ModelCall))) == []


def test_worker_deps_are_complete(make_deps: MakeDeps) -> None:
    deps, _ = make_deps({})
    assert isinstance(deps, WorkerDeps)
    assert implement_graph(deps.checkpointer) is not None
