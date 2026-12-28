"""`transition()`: the only code that changes a ticket's state (ARCHITECTURE.md 4.1).

Both functions here write inside the caller's transaction and don't commit, so a
caller can combine them with other work atomically (the queue claims a ticket and
moves it in one transaction). Their own writes go in a savepoint: if anything fails
part-way, none of them is kept. Typical use:

    async with sessions() as session, session.begin():
        await transition(session, ticket, State.TRIAGING, "Triage started", Actor.SYSTEM)
"""

from collections.abc import Mapping
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from cuttlefish.db.models import Ticket, TicketTransition, TimelineEvent, Visibility
from cuttlefish.lifecycle.rules import (
    Counters,
    TicketSnapshot,
    TransitionNotAllowed,
    TransitionPlan,
    check_transition,
)
from cuttlefish.lifecycle.settings import limits_from, load_owner_settings
from cuttlefish.lifecycle.states import Actor, Stage, State
from cuttlefish.request_types import RequestType

__all__ = ["TransitionNotAllowed", "create_ticket", "transition"]


async def create_ticket(
    session: AsyncSession,
    request_type: RequestType,
    intake: Mapping[str, str],
    reason: str = "Report received",
    *,
    requester_id: int | None = None,
) -> Ticket:
    """Create a ticket in *Received*, with its first history row and timeline event.

    `intake` must already be checked with `validate_submission()` and redacted.
    `requester_id` is the user who filed it, when it came through the portal. The
    spend limit is copied from the owner's settings.
    """
    settings = await load_owner_settings(session)
    async with session.begin_nested():
        ticket = Ticket(
            request_type=request_type.name,
            request_type_version=request_type.version,
            intake=dict(intake),
            requester_id=requester_id,
            state=State.RECEIVED,
            spend_limit_usd=settings.ticket_spend_limit_usd,
        )
        session.add(ticket)
        await session.flush()
        _record(session, ticket, None, reason, Actor.REQUESTER)
        await session.flush()
    return ticket


async def transition(
    session: AsyncSession,
    ticket: Ticket,
    to_state: State,
    reason: str,
    actor: Actor,
    *,
    queued_for: Stage | None = None,
    fault: bool = False,
) -> Ticket:
    """Move `ticket` to `to_state`, or raise `TransitionNotAllowed` and change nothing.

    Locks the ticket's row (`SELECT … FOR UPDATE`) and reloads it, so the check uses
    its current state even if another process changed it. Then, in one savepoint,
    updates the ticket (state, queue stage and time, counters), inserts its
    `ticket_transitions` row and inserts a timeline event.

    `queued_for` names the stage when `to_state` is *Queued*; see `rules.py` for the
    allowed moves. `reason` is recorded on both rows and shown on the timeline.

    `fault=True` marks a move to *Failed* because the system couldn't run the ticket's
    work (7.4). The ticket keeps the mark, shown to the owner as a badge, until its
    next move.
    """
    locked = await session.scalar(
        select(Ticket)
        .where(Ticket.id == ticket.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None:
        raise LookupError(f"Ticket {ticket.id} doesn't exist")
    settings = await load_owner_settings(session)
    snapshot = TicketSnapshot(
        state=locked.state,
        counters=Counters(locked.attempts, locked.rejections, locked.resubmissions),
        limits=limits_from(settings),
        queued_for=locked.queued_for,
    )
    plan = check_transition(snapshot, to_state, actor, queued_for, fault=fault)

    async with session.begin_nested():
        from_state = locked.state
        _apply(locked, plan)
        await session.flush()
        _record(session, locked, from_state, reason, actor)
        await session.flush()
    # Load the times the database set, so they can be read without another query.
    await session.refresh(locked, ["queued_at", "updated_at"])
    return locked


def _apply(ticket: Ticket, plan: TransitionPlan) -> None:
    ticket.state = plan.to_state
    ticket.queued_for = plan.queued_for
    # clock_timestamp(), not now(): now() is fixed for the whole transaction, and the
    # queue's order must hold even for tickets queued in the same transaction.
    ticket.queued_at = func.clock_timestamp() if plan.queued_for else None  # pyright: ignore[reportAttributeAccessIssue]
    ticket.attempts = plan.counters.attempts
    ticket.rejections = plan.counters.rejections
    ticket.resubmissions = plan.counters.resubmissions
    ticket.system_fault = plan.fault
    ticket.updated_at = func.now()  # pyright: ignore[reportAttributeAccessIssue]


def _record(
    session: AsyncSession,
    ticket: Ticket,
    from_state: State | None,
    reason: str,
    actor: Actor,
) -> None:
    session.add(
        TicketTransition(
            ticket_id=ticket.id,
            from_state=from_state,
            to_state=ticket.state,
            queued_for=ticket.queued_for,
            actor=actor,
            reason=reason,
        )
    )
    session.add(_timeline_event(ticket, from_state, reason, actor))


def _timeline_event(
    ticket: Ticket, from_state: State | None, reason: str, actor: Actor
) -> TimelineEvent:
    to = _label(ticket.state, ticket.queued_for)
    data: dict[str, Any] = {
        "from_state": from_state,
        "to_state": ticket.state,
        "queued_for": ticket.queued_for,
        "actor": actor,
    }
    if ticket.system_fault:
        data["system_fault"] = True
    return TimelineEvent(
        ticket_id=ticket.id,
        kind="state_changed",
        visibility=Visibility.REQUESTER,
        message=f"{to}: {reason}",
        data=data,
    )


# State names as the spec writes them (section 8).
LABELS: dict[State, str] = {
    State.RECEIVED: "Received",
    State.TRIAGING: "Triaging",
    State.QUEUED: "Queued",
    State.SPECIFYING: "Specifying",
    State.IMPLEMENTING: "Implementing",
    State.VERIFYING: "Verifying",
    State.PREVIEW_READY: "Preview ready",
    State.RE_VERIFYING: "Re-verifying",
    State.APPROVED: "Approved",
    State.MERGED: "Merged",
    State.NOT_MERGED: "Not merged",
    State.DUPLICATE: "Duplicate",
    State.NEEDS_MORE_INFO: "Needs more info",
    State.OUT_OF_SCOPE: "Out of scope",
    State.NEEDS_OWNER: "Needs owner",
    State.FAILED: "Failed",
    State.REJECTED_FINAL: "Rejected (final)",
    State.EXPIRED_NO_RESPONSE: "Expired, no response",
    State.CANCELLED: "Cancelled",
}
STAGE_LABELS: dict[Stage, str] = {
    Stage.SPECIFY: "specify",
    Stage.IMPLEMENT: "implement",
    Stage.RE_VERIFY: "re-verify",
}


def _label(state: State, queued_for: Stage | None) -> str:
    """How a state reads on the timeline, for example "Queued, to implement"."""
    if queued_for is not None:
        return f"Queued, to {STAGE_LABELS[queued_for]}"
    return LABELS[state]
