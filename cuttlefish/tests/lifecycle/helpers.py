"""Helpers for lifecycle tests: tickets created and moved only through the lifecycle."""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from cuttlefish.db.models import Ticket, TicketTransition, TimelineEvent
from cuttlefish.lifecycle.states import Actor, Stage, State
from cuttlefish.lifecycle.transitions import create_ticket, transition
from cuttlefish.request_types import load_request_types

BUG_REPORT = {
    "title": "Saving a task loses its due date",
    "steps_to_reproduce": "1. Open a task\n2. Set a due date\n3. Save",
    "expected_result": "The due date is kept",
    "actual_result": "The due date is empty after saving",
    "page_url": "/tasks/12",
}

type Step = tuple[State, Actor] | tuple[State, Actor, Stage]

SYS, REQ, OWN = Actor.SYSTEM, Actor.REQUESTER, Actor.OWNER

# From Received to Preview ready along the main path.
TO_QUEUED: list[Step] = [(State.TRIAGING, SYS), (State.QUEUED, SYS, Stage.SPECIFY)]
TO_PREVIEW_READY: list[Step] = [
    *TO_QUEUED,
    (State.SPECIFYING, SYS),
    (State.IMPLEMENTING, SYS),
    (State.VERIFYING, SYS),
    (State.PREVIEW_READY, SYS),
]


async def new_ticket(session: AsyncSession, title: str = BUG_REPORT["title"]) -> Ticket:
    bug = load_request_types()["bug"]
    return await create_ticket(session, bug, {**BUG_REPORT, "title": title})


async def walk(session: AsyncSession, ticket: Ticket, steps: list[Step]) -> Ticket:
    for step in steps:
        to_state, actor, *stage = step
        queued_for = stage[0] if stage else None
        reason = f"test step to {to_state}"
        ticket = await transition(session, ticket, to_state, reason, actor, queued_for=queued_for)
    return ticket


async def history(session: AsyncSession, ticket_id: int) -> list[tuple[State | None, State]]:
    rows = await session.execute(
        select(TicketTransition.from_state, TicketTransition.to_state)
        .where(TicketTransition.ticket_id == ticket_id)
        .order_by(TicketTransition.id)
    )
    return [(from_state, to_state) for from_state, to_state in rows]


async def row_counts(session: AsyncSession) -> tuple[int, int, int]:
    """Rows in tickets, ticket_transitions and timeline_events."""
    counts = [
        await session.scalar(select(func.count()).select_from(model))
        for model in (Ticket, TicketTransition, TimelineEvent)
    ]
    tickets, transitions, events = (count or 0 for count in counts)
    return tickets, transitions, events
