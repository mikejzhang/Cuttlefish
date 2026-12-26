"""A ticket's live updates over server-sent events (7.8, ARCHITECTURE 9).

`GET /api/tickets/{id}/events` streams two kinds of event:

- `timeline`: a new timeline event, as the ticket page shows it, with the event's id
  as the SSE id. The viewer sees only what the ticket page would show them.
- `ticket`: the ticket's state and, for the owner, its running cost; sent first and
  again whenever either changes (a model call changes the cost without a timeline event).

A stream starts after the id in `Last-Event-ID` (sent by the browser when it reconnects),
else after the `after` query parameter (the newest event the page already has), else
from the beginning.

**Out-of-order commits.** Event ids are given out at insert, but transactions commit in
their own order: if the owner's action and the worker write to the same ticket at once,
id 11 may become visible before id 10. Reading only `id > cursor` would then skip 10 for
good. So each read also looks at the ticket's latest `RECENT_WINDOW` events and sends
any not yet sent on this stream. A new stream can't know what an earlier one sent, so
it may send up to `RECENT_WINDOW` events the page already has; the page ignores events
it has by id.
"""

from collections.abc import AsyncIterable
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from cuttlefish.api.deps import CurrentUser, DbSession, ServicesDep
from cuttlefish.api.routes.tickets import (
    Cost,
    state_label,
    ticket_cost,
    timeline_entry,
    visible_events,
)
from cuttlefish.db.models import Ticket, TimelineEvent, UserRole
from cuttlefish.lifecycle.states import Stage, State

router = APIRouter(prefix="/api")

RECENT_WINDOW = 50


class TicketStatus(BaseModel):
    state: State
    queued_for: Stage | None
    state_label: str
    updated_at: datetime
    cost: Cost | None  # owner only


@dataclass(frozen=True)
class Viewer:
    ticket_id: int
    is_owner: bool


async def viewer(ticket_id: int, user: CurrentUser, db: DbSession) -> Viewer:
    """Who is following which ticket: checked before the stream starts, while a refusal
    can still be an HTTP status."""
    if await db.get(Ticket, ticket_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No ticket {ticket_id}")
    is_owner = user.role is UserRole.OWNER
    await db.close()  # give back its connection now, not when the stream ends
    return Viewer(ticket_id, is_owner)


@router.get("/tickets/{ticket_id}/events", response_class=EventSourceResponse)
async def ticket_events(
    target: Annotated[Viewer, Depends(viewer)],
    services: ServicesDep,
    last_event_id: Annotated[int | None, Header()] = None,
    after: Annotated[int, Query(ge=0)] = 0,
) -> AsyncIterable[ServerSentEvent]:
    ticket_id, is_owner = target.ticket_id, target.is_owner
    sessions, listener = services.sessions, services.listener
    assert sessions is not None, "set by the app's lifespan"  # noqa: S101
    assert listener is not None, "set by the app's lifespan"  # noqa: S101

    cursor = last_event_id if last_event_id is not None else after
    sent: set[int] = set()
    last_status: TicketStatus | None = None
    # Subscribe before the first read, so nothing committed in between is missed.
    with listener.subscribe(ticket_id) as wake:
        while True:
            wake.clear()
            # A session per read: a waiting stream holds no database connection.
            async with sessions() as session:
                events = await _unsent_events(session, ticket_id, cursor, sent, is_owner=is_owner)
                ticket_status = await _status(session, ticket_id, is_owner=is_owner)
            for event in events:
                yield ServerSentEvent(
                    event="timeline",
                    id=str(event.id),
                    data=timeline_entry(event, is_owner=is_owner),
                )
                sent.add(event.id)
                cursor = max(cursor, event.id)
            if ticket_status is None:
                return  # the ticket is gone
            if ticket_status != last_status:
                yield ServerSentEvent(event="ticket", data=ticket_status)
                last_status = ticket_status
            await wake.wait()


async def _unsent_events(
    session: AsyncSession, ticket_id: int, cursor: int, sent: set[int], *, is_owner: bool
) -> list[TimelineEvent]:
    """Events after the cursor, plus any of the latest few not yet sent (see above).

    Forgets sent ids below the window, which no later read can return again."""
    visible = visible_events(ticket_id, is_owner=is_owner)
    newer = list(await session.scalars(visible.where(TimelineEvent.id > cursor)))
    recent = list(
        await session.scalars(visible.order_by(TimelineEvent.id.desc()).limit(RECENT_WINDOW))
    )
    if recent:
        floor = min(event.id for event in recent)
        sent.intersection_update({i for i in sent if i >= floor})
    unsent = {event.id: event for event in [*newer, *recent] if event.id not in sent}
    return [unsent[i] for i in sorted(unsent)]


async def _status(session: AsyncSession, ticket_id: int, *, is_owner: bool) -> TicketStatus | None:
    ticket = await session.get(Ticket, ticket_id)
    if ticket is None:
        return None
    return TicketStatus(
        state=ticket.state,
        queued_for=ticket.queued_for,
        state_label=state_label(ticket.state, ticket.queued_for),
        updated_at=ticket.updated_at,
        cost=await ticket_cost(session, ticket) if is_owner else None,
    )
