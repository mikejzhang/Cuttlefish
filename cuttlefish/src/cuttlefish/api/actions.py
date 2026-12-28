"""What a person can do to a ticket from the portal (7.2, 7.9), as lifecycle moves.

Each action is one move through `transition()`. Which moves are allowed, and when, is
the lifecycle's business (`lifecycle/rules.py`); this module only names the move each
action makes, so the API can carry it out and the ticket page can offer only the
actions the rules would allow right now.
"""

from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from cuttlefish.db.models import AcceptanceTest, Ticket, TicketTransition, User, UserRole
from cuttlefish.lifecycle.rules import (
    Counters,
    TicketSnapshot,
    TransitionNotAllowed,
    check_transition,
)
from cuttlefish.lifecycle.settings import limits_from, load_owner_settings
from cuttlefish.lifecycle.states import Actor, Stage, State


class Action(StrEnum):
    CANCEL = "cancel"
    RETRY = "retry"
    SEND_BACK = "send_back"
    OVERRIDE_TRIAGE = "override_triage"
    RESUBMIT = "resubmit"


TRIAGE_OUTCOMES = frozenset({State.DUPLICATE, State.OUT_OF_SCOPE, State.NEEDS_MORE_INFO})


@dataclass(frozen=True)
class Move:
    to_state: State
    queued_for: Stage | None
    actor: Actor


async def move_for(db: AsyncSession, ticket: Ticket, action: Action) -> Move | None:
    """The move the action makes from the ticket's state, or None if it has none there."""
    match action:
        case Action.CANCEL:
            return Move(State.CANCELLED, None, Actor.OWNER)
        case Action.RETRY if ticket.state is State.FAILED:
            return Move(State.QUEUED, await retry_stage(db, ticket.id), Actor.OWNER)
        case Action.SEND_BACK if ticket.state is State.NEEDS_OWNER:
            return Move(State.QUEUED, Stage.IMPLEMENT, Actor.OWNER)
        case Action.OVERRIDE_TRIAGE if ticket.state in TRIAGE_OUTCOMES:
            return Move(State.QUEUED, Stage.SPECIFY, Actor.OWNER)
        case Action.RESUBMIT if ticket.state is State.NEEDS_MORE_INFO:
            return Move(State.TRIAGING, None, Actor.REQUESTER)
        case _:
            return None


def may_take(user: User, ticket: Ticket, action: Action) -> bool:
    """Whether the person is the one who takes this action: the owner for the owner's
    controls, the ticket's own requester for resubmitting."""
    if action is Action.RESUBMIT:
        return ticket.requester_id == user.id
    return user.role is UserRole.OWNER


async def retry_stage(db: AsyncSession, ticket_id: int) -> Stage:
    """Where a *Failed* ticket goes back to (7.9): Re-verify if it failed there, else
    Implement if it has a frozen acceptance test, else Specify."""
    failed_from = await db.scalar(
        select(TicketTransition.from_state)
        .where(TicketTransition.ticket_id == ticket_id, TicketTransition.to_state == State.FAILED)
        .order_by(TicketTransition.id.desc())
        .limit(1)
    )
    if failed_from is State.RE_VERIFYING:
        return Stage.RE_VERIFY
    return Stage.IMPLEMENT if await has_frozen_test(db, ticket_id) else Stage.SPECIFY


async def has_frozen_test(db: AsyncSession, ticket_id: int) -> bool:
    return bool(
        await db.scalar(
            select(exists().where(AcceptanceTest.ticket_id == ticket_id, AcceptanceTest.frozen))
        )
    )


async def allowed_actions(db: AsyncSession, ticket: Ticket, user: User) -> list[Action]:
    """The actions this person may take on the ticket now, in a fixed order."""
    candidates = [action for action in Action if may_take(user, ticket, action)]
    if not candidates:
        return []
    snapshot = TicketSnapshot(
        state=ticket.state,
        counters=Counters(ticket.attempts, ticket.rejections, ticket.resubmissions),
        limits=limits_from(await load_owner_settings(db)),
        queued_for=ticket.queued_for,
    )
    allowed: list[Action] = []
    for action in candidates:
        move = await move_for(db, ticket, action)
        if move is None:
            continue
        try:
            check_transition(snapshot, move.to_state, move.actor, move.queued_for)
        except TransitionNotAllowed:
            continue
        allowed.append(action)
    return allowed
