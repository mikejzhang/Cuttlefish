from decimal import Decimal

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.db.models import OwnerSettings, Ticket, TicketTransition, TimelineEvent, Visibility
from cuttlefish.lifecycle import transitions
from cuttlefish.lifecycle.states import Actor, Stage, State
from cuttlefish.lifecycle.transitions import TransitionNotAllowed, transition
from tests.lifecycle.helpers import (
    OWN,
    REQ,
    SYS,
    TO_PREVIEW_READY,
    TO_QUEUED,
    history,
    new_ticket,
    row_counts,
    walk,
)


async def test_create_ticket_starts_in_received_with_its_history(db_session: AsyncSession) -> None:
    ticket = await new_ticket(db_session)
    await db_session.commit()

    assert ticket.state is State.RECEIVED
    assert (ticket.request_type, ticket.request_type_version) == ("bug", 2)
    assert ticket.intake["page_url"] == "/tasks/12"
    assert ticket.spend_limit_usd == Decimal("2")
    assert await history(db_session, ticket.id) == [(None, State.RECEIVED)]
    assert await row_counts(db_session) == (1, 1, 1)


async def test_accepted_move_writes_ticket_history_and_timeline(db_session: AsyncSession) -> None:
    ticket = await new_ticket(db_session)
    await transition(db_session, ticket, State.TRIAGING, "Triage started", SYS)
    await db_session.commit()

    assert ticket.state is State.TRIAGING
    row = await db_session.scalar(
        select(TicketTransition).where(TicketTransition.to_state == State.TRIAGING)
    )
    assert row is not None
    assert (row.from_state, row.actor, row.reason) == (State.RECEIVED, SYS, "Triage started")
    event = await db_session.scalar(select(TimelineEvent).order_by(TimelineEvent.id.desc()))
    assert event is not None
    assert (event.kind, event.visibility) == ("state_changed", Visibility.REQUESTER)
    assert event.message == "Triaging: Triage started"
    assert event.data == {
        "from_state": "received",
        "to_state": "triaging",
        "queued_for": None,
        "actor": "system",
    }
    assert await row_counts(db_session) == (1, 2, 2)


async def test_queueing_records_the_stage_and_time(db_session: AsyncSession) -> None:
    ticket = await walk(db_session, await new_ticket(db_session), TO_QUEUED)
    assert (ticket.state, ticket.queued_for) == (State.QUEUED, Stage.SPECIFY)
    assert ticket.queued_at is not None
    event = await db_session.scalar(select(TimelineEvent).order_by(TimelineEvent.id.desc()))
    assert event is not None
    assert event.message.startswith("Queued, to specify:")

    ticket = await transition(db_session, ticket, State.SPECIFYING, "Picked up", SYS)
    assert (ticket.queued_for, ticket.queued_at) == (None, None)


async def test_counters_are_saved(db_session: AsyncSession) -> None:
    ticket = await new_ticket(db_session)
    await walk(db_session, ticket, [(State.TRIAGING, SYS), (State.NEEDS_MORE_INFO, SYS)])
    ticket = await transition(db_session, ticket, State.TRIAGING, "Resubmitted", REQ)
    await db_session.commit()

    stored = await db_session.scalar(select(Ticket.resubmissions).where(Ticket.id == ticket.id))
    assert stored == 1


async def test_refused_move_changes_nothing(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        ticket = await new_ticket(session)
        await session.commit()
        before = await row_counts(session)

        with pytest.raises(TransitionNotAllowed, match="from received to merged"):
            await transition(session, ticket, State.MERGED, "Not allowed", SYS)
        with pytest.raises(TransitionNotAllowed, match="only owner"):
            await transition(session, ticket, State.CANCELLED, "Not allowed", REQ)
        await session.commit()

    async with session_factory() as session:
        assert await row_counts(session) == before
        assert await session.scalar(select(Ticket.state)) is State.RECEIVED


async def test_failure_part_way_leaves_no_partial_change(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with session_factory() as session:
        ticket = await new_ticket(session)
        await session.commit()
        before = await row_counts(session)

        def fail(*args: object) -> TimelineEvent:
            raise RuntimeError("database went away while writing the timeline")

        # The ticket row has already been updated when the timeline event is built.
        monkeypatch.setattr(transitions, "_timeline_event", fail)
        with pytest.raises(RuntimeError, match="went away"):
            await transition(session, ticket, State.TRIAGING, "Triage started", SYS)
        # The caller's transaction carries on, and committing keeps nothing of the move.
        await session.commit()

    async with session_factory() as session:
        assert await row_counts(session) == before
        assert await session.scalar(select(Ticket.state)) is State.RECEIVED


async def test_the_check_uses_the_current_state_not_a_stale_copy(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as first:
        stale = await new_ticket(first)
        await first.commit()

        async with session_factory() as second:
            fresh = await second.get_one(Ticket, stale.id)
            await transition(second, fresh, State.TRIAGING, "Triage started", SYS)
            await second.commit()

        assert stale.state is State.RECEIVED  # this copy hasn't seen the change
        with pytest.raises(TransitionNotAllowed, match="from triaging to triaging"):
            await transition(first, stale, State.TRIAGING, "Triage started again", SYS)


async def test_limits_come_from_the_owner_settings(db_session: AsyncSession) -> None:
    await db_session.execute(update(OwnerSettings).values(rejection_limit=1))
    ticket = await walk(db_session, await new_ticket(db_session), TO_PREVIEW_READY)

    with pytest.raises(TransitionNotAllowed, match="reaches the limit \\(1\\)"):
        await transition(
            db_session, ticket, State.QUEUED, "Fix is wrong", REQ, queued_for=Stage.IMPLEMENT
        )
    ticket = await transition(db_session, ticket, State.REJECTED_FINAL, "Fix is wrong", OWN)
    assert ticket.rejections == 1


async def test_actor_is_recorded(db_session: AsyncSession) -> None:
    ticket = await new_ticket(db_session)
    await transition(db_session, ticket, State.CANCELLED, "Reported by mistake", Actor.OWNER)
    actor = await db_session.scalar(
        select(TicketTransition.actor).where(TicketTransition.to_state == State.CANCELLED)
    )
    assert actor is Actor.OWNER


async def test_a_system_fault_is_marked_until_the_ticket_moves_on(
    db_session: AsyncSession,
) -> None:
    """7.4: the mark the owner's badge reads is set by the fault and cleared by the retry."""
    ticket = await walk(db_session, await new_ticket(db_session), TO_QUEUED)
    ticket = await transition(db_session, ticket, State.SPECIFYING, "Claimed", SYS)
    ticket = await transition(db_session, ticket, State.FAILED, "Stuck", SYS, fault=True)
    await db_session.commit()
    assert (ticket.state, ticket.system_fault) == (State.FAILED, True)
    event = await db_session.scalar(select(TimelineEvent).order_by(TimelineEvent.id.desc()))
    assert event is not None
    assert event.data is not None
    assert event.data["system_fault"] is True

    ticket = await transition(
        db_session, ticket, State.QUEUED, "Docker is back", OWN, queued_for=Stage.SPECIFY
    )
    await db_session.commit()
    assert ticket.system_fault is False


async def test_an_ordinary_failure_is_not_marked_as_a_system_fault(
    db_session: AsyncSession,
) -> None:
    ticket = await walk(db_session, await new_ticket(db_session), TO_QUEUED)
    ticket = await transition(db_session, ticket, State.SPECIFYING, "Claimed", SYS)
    ticket = await transition(db_session, ticket, State.FAILED, "Spend limit", SYS)
    await db_session.commit()
    assert (ticket.state, ticket.system_fault) == (State.FAILED, False)


async def test_the_database_keeps_the_system_fault_mark_to_failed_tickets(
    db_session: AsyncSession,
) -> None:
    ticket = await new_ticket(db_session)
    await db_session.commit()
    with pytest.raises(IntegrityError, match="system_fault_only_failed"):
        await db_session.execute(
            update(Ticket).where(Ticket.id == ticket.id).values(system_fault=True)
        )
