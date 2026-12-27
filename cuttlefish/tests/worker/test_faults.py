"""A ticket whose work the system can't run (spec 7.4): the worker keeps trying for the
owner's time limit, then fails it as a system fault and moves on to the next ticket.

The fake backend refuses every sandbox, as Docker did in the evaluation run behind
#48. Time is a fake clock the test moves forward, so nothing waits for minutes.
"""

import asyncio
from collections.abc import Awaitable, Callable

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.db.models import Ticket, TimelineEvent, Visibility
from cuttlefish.lifecycle.queue import enqueue
from cuttlefish.lifecycle.states import Actor, Stage, State
from cuttlefish.lifecycle.transitions import transition
from cuttlefish.worker.__main__ import _agent_loop  # pyright: ignore[reportPrivateUsage]
from cuttlefish.worker.agent import WorkerDeps, agent_step
from cuttlefish.worker.faults import SYSTEM_FAULT_REASON, FaultWatch
from tests.harness.fakes import FakeBackend
from tests.lifecycle.helpers import new_ticket
from tests.worker.conftest import MakeDeps
from tests.worker.test_agent import FINISH_FIX, FIX, SPECIFY_REPLIES, set_owner

S = State
REFUSED = RuntimeError('bind source path does not exist: "/workspaces/ticket-1"')


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


async def queue_ticket(sessions: async_sessionmaker[AsyncSession]) -> int:
    async with sessions() as session, session.begin():
        ticket = await new_ticket(session)
        ticket = await transition(session, ticket, S.TRIAGING, "Triage", Actor.SYSTEM)
        ticket = await enqueue(session, ticket, Stage.SPECIFY, "Actionable", Actor.SYSTEM)
    return ticket.id


async def get(sessions: async_sessionmaker[AsyncSession], ticket_id: int) -> Ticket:
    async with sessions() as session:
        return await session.get_one(Ticket, ticket_id)


async def failed_round(deps: WorkerDeps) -> BaseException:
    """One agent round, which must fail because the sandbox is refused."""
    with pytest.raises(RuntimeError, match="bind source path") as raised:
        await agent_step(deps)
    return raised.value


async def until(check: Callable[[], Awaitable[bool]], timeout_s: float = 20) -> None:
    async with asyncio.timeout(timeout_s):
        while not await check():  # noqa: ASYNC110  (the state is in the database)
            await asyncio.sleep(0.02)


async def test_a_ticket_that_cant_start_fails_after_the_time_limit(
    make_deps: MakeDeps,
    session_factory: async_sessionmaker[AsyncSession],
    backend: FakeBackend,
) -> None:
    ticket_id = await queue_ticket(session_factory)
    await set_owner(session_factory, system_fault_minutes=3)
    backend.script.sandbox_error = REFUSED
    deps, fake = make_deps({})
    clock = FakeClock()
    watch = FaultWatch(clock)

    for now in (0, 60, 179):  # tries again and again, within the limit
        clock.now = now
        assert not await watch.after_error(deps, await failed_round(deps))
        assert (await get(session_factory, ticket_id)).state is S.SPECIFYING

    clock.now = 180
    assert await watch.after_error(deps, await failed_round(deps))

    ticket = await get(session_factory, ticket_id)
    assert (ticket.state, ticket.system_fault) == (S.FAILED, True)
    assert len(backend.calls.policies) == 4  # really tried, once a round
    assert fake.calls == []  # the model was never called
    async with session_factory() as session:
        events = list(
            await session.scalars(
                select(TimelineEvent)
                .where(TimelineEvent.ticket_id == ticket_id)
                .order_by(TimelineEvent.id.desc())
                .limit(2)
            )
        )
    owner_event, moved = events
    assert moved.message == f"Failed: {SYSTEM_FAULT_REASON}"  # what the requester reads
    assert moved.visibility is Visibility.REQUESTER
    assert (owner_event.kind, owner_event.visibility) == ("stage_failed", Visibility.OWNER)
    assert owner_event.data == {
        "stage": "specify",
        "outcome": "system_fault",
        "error_type": "RuntimeError",
        "error": str(REFUSED),
    }
    assert "for 3 minutes" in owner_event.message
    assert "bind source path does not exist" in owner_event.message


async def test_work_that_gets_further_starts_the_count_again(
    make_deps: MakeDeps,
    session_factory: async_sessionmaker[AsyncSession],
    backend: FakeBackend,
) -> None:
    """A ticket that keeps failing but gets further each time isn't stuck: here Specify
    fails, then succeeds, then Implement fails for most of the limit again."""
    ticket_id = await queue_ticket(session_factory)
    await set_owner(session_factory, system_fault_minutes=1)
    deps, _ = make_deps({"specify": SPECIFY_REPLIES, "implement": [FIX, FINISH_FIX]})
    clock = FakeClock()
    watch = FaultWatch(clock)

    backend.script.sandbox_error = REFUSED
    assert not await watch.after_error(deps, await failed_round(deps))
    clock.now = 59
    backend.script.sandbox_error = None
    assert await agent_step(deps)  # Specify gets its test written
    watch.reset()
    assert (await get(session_factory, ticket_id)).state is S.IMPLEMENTING

    backend.script.sandbox_error = REFUSED
    assert not await watch.after_error(deps, await failed_round(deps))
    clock.now = 59 + 59
    assert not await watch.after_error(deps, await failed_round(deps))
    assert (await get(session_factory, ticket_id)).state is S.IMPLEMENTING
    clock.now = 59 + 60
    assert await watch.after_error(deps, await failed_round(deps))
    ticket = await get(session_factory, ticket_id)
    assert (ticket.state, ticket.system_fault) == (S.FAILED, True)


async def test_a_ticket_the_owner_cancels_meanwhile_is_left_alone(
    make_deps: MakeDeps,
    session_factory: async_sessionmaker[AsyncSession],
    backend: FakeBackend,
) -> None:
    ticket_id = await queue_ticket(session_factory)
    await set_owner(session_factory, system_fault_minutes=1)
    backend.script.sandbox_error = REFUSED
    deps, _ = make_deps({})
    clock = FakeClock()
    watch = FaultWatch(clock)
    assert not await watch.after_error(deps, await failed_round(deps))

    async with session_factory() as session, session.begin():
        ticket = await session.get_one(Ticket, ticket_id)
        await transition(session, ticket, S.CANCELLED, "Not needed", Actor.OWNER)
    clock.now = 600
    assert not await watch.after_error(deps, REFUSED)
    ticket = await get(session_factory, ticket_id)
    assert (ticket.state, ticket.system_fault) == (S.CANCELLED, False)


async def test_the_worker_moves_on_to_the_next_ticket(
    make_deps: MakeDeps,
    session_factory: async_sessionmaker[AsyncSession],
    backend: FakeBackend,
) -> None:
    """The agent loop itself: the stuck ticket holds the queue until it fails, then the
    next ticket is worked on and reaches *Preview ready*."""
    stuck = await queue_ticket(session_factory)
    waiting = await queue_ticket(session_factory)
    await set_owner(session_factory, system_fault_minutes=10)
    backend.script.sandbox_error = REFUSED
    deps, _ = make_deps({"specify": SPECIFY_REPLIES, "implement": [FIX, FINISH_FIX]})
    clock = FakeClock()

    async def is_in(ticket_id: int, state: State) -> bool:
        return (await get(session_factory, ticket_id)).state is state

    async def tried_three_times() -> bool:
        return len(backend.calls.policies) >= 3

    loop = asyncio.create_task(_agent_loop(deps, FaultWatch(clock)))
    try:
        await until(tried_three_times)
        assert await is_in(stuck, S.SPECIFYING)
        assert await is_in(waiting, S.QUEUED)  # the queue waits behind it

        clock.now = 10 * 60
        await until(lambda: is_in(stuck, S.FAILED))
        backend.script.sandbox_error = None  # Docker recovers; the clock no longer moves
        await until(lambda: is_in(waiting, S.PREVIEW_READY))
    finally:
        deps.stop.set()
        await loop
    assert (await get(session_factory, stuck)).system_fault
