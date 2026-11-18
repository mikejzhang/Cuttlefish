"""The queue (spec 7.4): tickets waiting for the agent, worked on one at a time.

The queue is the *Queued* state (ARCHITECTURE.md 4.1). A queued ticket records the
stage it waits for and when it joined, and the oldest is taken first. Like
`transition()`, these functions work inside the caller's transaction:

    async with sessions() as session, session.begin():
        ticket = await claim_next(session)  # None if paused, busy or empty
"""

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from cuttlefish.db.models import OwnerSettings, Ticket
from cuttlefish.lifecycle.states import AGENT_STATES, STAGE_STATE, Actor, Stage, State
from cuttlefish.lifecycle.transitions import transition


async def enqueue(
    session: AsyncSession, ticket: Ticket, stage: Stage, reason: str, actor: Actor
) -> Ticket:
    """Put a ticket at the back of the queue, waiting for `stage`."""
    return await transition(session, ticket, State.QUEUED, reason, actor, queued_for=stage)


async def claim_next(session: AsyncSession) -> Ticket | None:
    """Take the oldest queued ticket and move it into the stage it waits for.

    Returns None, changing nothing, when the pipeline is paused (7.9), when another
    ticket holds the agent (7.4), or when the queue is empty.

    Claims are serialised by locking the settings row, so two claims at once can't
    both find the agent free. The ticket itself is selected with `FOR UPDATE SKIP
    LOCKED`, so a queued ticket that someone else is changing (an owner cancelling
    it, say) is passed over rather than holding up the queue.
    """
    settings = await session.scalar(
        select(OwnerSettings)
        .where(OwnerSettings.id == 1)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if settings is None:
        raise RuntimeError("The settings row is missing; run the migrations")
    if settings.paused:
        return None
    if await session.scalar(select(exists().where(Ticket.state.in_(AGENT_STATES)))):
        return None

    ticket = await session.scalar(
        select(Ticket)
        .where(Ticket.state == State.QUEUED)
        .order_by(Ticket.queued_at, Ticket.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if ticket is None:
        return None
    if ticket.queued_for is None:  # prevented by the ck_tickets_queued_has_stage constraint
        raise RuntimeError(f"Queued ticket {ticket.id} has no stage")
    stage_state = STAGE_STATE[ticket.queued_for]
    return await transition(session, ticket, stage_state, "Taken from the queue", Actor.SYSTEM)
