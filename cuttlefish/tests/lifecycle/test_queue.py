import asyncio

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.db.models import OwnerSettings, Ticket
from cuttlefish.lifecycle.queue import claim_next, enqueue
from cuttlefish.lifecycle.states import Stage, State
from tests.lifecycle.helpers import REQ, SYS, new_ticket, walk

type Sessions = async_sessionmaker[AsyncSession]


async def queued_ticket(session: AsyncSession, title: str) -> Ticket:
    ticket = await new_ticket(session, title)
    await walk(session, ticket, [(State.TRIAGING, SYS)])
    return await enqueue(session, ticket, Stage.SPECIFY, "Triaged actionable", SYS)


async def finish_with_agent(session: AsyncSession, ticket: Ticket) -> Ticket:
    """Take a claimed ticket through to Preview ready, freeing the agent."""
    return await walk(
        session,
        ticket,
        [(State.IMPLEMENTING, SYS), (State.VERIFYING, SYS), (State.PREVIEW_READY, SYS)],
    )


async def claim(sessions: Sessions) -> Ticket | None:
    async with sessions() as session, session.begin():
        return await claim_next(session)


async def test_empty_queue_gives_nothing(db_session: AsyncSession) -> None:
    assert await claim_next(db_session) is None


async def test_claim_moves_the_ticket_into_its_stage(db_session: AsyncSession) -> None:
    ticket = await queued_ticket(db_session, "A")
    claimed = await claim_next(db_session)
    assert claimed is not None
    assert claimed.id == ticket.id
    assert (claimed.state, claimed.queued_for, claimed.queued_at) == (
        State.SPECIFYING,
        None,
        None,
    )


async def test_first_in_first_out(db_session: AsyncSession) -> None:
    titles = ["A", "B", "C"]
    for title in titles:
        await queued_ticket(db_session, title)

    claimed: list[str] = []
    while ticket := await claim_next(db_session):
        claimed.append(ticket.intake["title"])
        await finish_with_agent(db_session, ticket)
    assert claimed == titles


async def test_a_rejected_ticket_goes_to_the_back(db_session: AsyncSession) -> None:
    a = await queued_ticket(db_session, "A")
    await queued_ticket(db_session, "B")
    await queued_ticket(db_session, "C")

    first = await claim_next(db_session)
    assert first is not None
    assert first.id == a.id
    a = await finish_with_agent(db_session, first)

    second = await claim_next(db_session)
    assert second is not None
    assert second.intake["title"] == "B"
    await finish_with_agent(db_session, second)

    # A is rejected after C joined the queue, so C is taken before A.
    await enqueue(db_session, a, Stage.IMPLEMENT, "Rejected: fix is wrong", REQ)
    third = await claim_next(db_session)
    assert third is not None
    assert third.intake["title"] == "C"
    await finish_with_agent(db_session, third)
    fourth = await claim_next(db_session)
    assert fourth is not None
    assert (fourth.id, fourth.state) == (a.id, State.IMPLEMENTING)


async def test_nothing_is_claimed_while_another_ticket_holds_the_agent(
    db_session: AsyncSession,
) -> None:
    await queued_ticket(db_session, "A")
    await queued_ticket(db_session, "B")
    first = await claim_next(db_session)
    assert first is not None

    assert await claim_next(db_session) is None  # A is specifying
    for holding in [State.IMPLEMENTING, State.VERIFYING]:
        first = await walk(db_session, first, [(holding, SYS)])
        assert await claim_next(db_session) is None

    await walk(db_session, first, [(State.PREVIEW_READY, SYS)])
    assert await claim_next(db_session) is not None


async def test_nothing_is_claimed_while_paused(db_session: AsyncSession) -> None:
    await queued_ticket(db_session, "A")
    await db_session.execute(update(OwnerSettings).values(paused=True))
    assert await claim_next(db_session) is None
    assert await db_session.scalar(select(Ticket.state)) is State.QUEUED

    await db_session.execute(update(OwnerSettings).values(paused=False))
    assert await claim_next(db_session) is not None


async def test_concurrent_claims_never_take_the_same_ticket_or_two_at_once(
    session_factory: Sessions,
) -> None:
    async with session_factory() as session, session.begin():
        for title in ["A", "B", "C"]:
            await queued_ticket(session, title)

    results = await asyncio.gather(*(claim(session_factory) for _ in range(5)))

    claimed = [ticket for ticket in results if ticket is not None]
    assert [ticket.intake["title"] for ticket in claimed] == ["A"]
    async with session_factory() as session:
        states = (await session.scalars(select(Ticket.state).order_by(Ticket.id))).all()
        assert states == [State.SPECIFYING, State.QUEUED, State.QUEUED]


async def test_a_locked_ticket_is_skipped_not_waited_for(session_factory: Sessions) -> None:
    async with session_factory() as session, session.begin():
        a = await queued_ticket(session, "A")
        await queued_ticket(session, "B")

    async with session_factory() as holder, holder.begin():
        # Someone else is changing A (an owner cancelling it, say) and holds its row.
        await holder.execute(select(Ticket).where(Ticket.id == a.id).with_for_update())
        claimed = await asyncio.wait_for(claim(session_factory), timeout=5)

    assert claimed is not None
    assert claimed.intake["title"] == "B"
