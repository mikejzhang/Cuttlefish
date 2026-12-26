"""What the ticket page shows about a real run (7.8, task 3.9): the time spent in each
stage with its cost, the acceptance test (7.3) and a blocked fix's evidence (7.4a).

Times come from `ticket_transitions`: each move starts a period in its new state that
lasts until the next move. A state entered more than once (an implement-verify loop, a
retry) adds up. The current stage is still running, so it reports when it began and the
page counts on from there.
"""

from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from cuttlefish.db.models import (
    AcceptanceTest,
    ModelCall,
    Ticket,
    TicketTransition,
    TimelineEvent,
)
from cuttlefish.lifecycle.states import State
from cuttlefish.lifecycle.transitions import LABELS

# The stages a run passes through, in order: the agent's work and the wait for it.
TIMED = (
    State.TRIAGING,
    State.QUEUED,
    State.SPECIFYING,
    State.IMPLEMENTING,
    State.VERIFYING,
    State.RE_VERIFYING,
)
# `model_calls.stage` names the stage that made each call.
COST_STAGE = {
    "triage": State.TRIAGING,
    "specify": State.SPECIFYING,
    "implement": State.IMPLEMENTING,
}


class StageTime(BaseModel):
    state: State
    label: str
    seconds: float  # finished time in this stage
    running_since: datetime | None  # set while the ticket is in this stage now
    cost_usd: Decimal | None  # owner only; None for stages that make no model calls


class AcceptanceTestOut(BaseModel):
    version: int
    path: str
    content: str
    failed_on_original: bool
    frozen: bool
    created_at: datetime


async def stage_times(db: AsyncSession, ticket: Ticket, *, is_owner: bool) -> list[StageTime]:
    moves = [
        (state, created_at)
        for state, created_at in await db.execute(
            select(TicketTransition.to_state, TicketTransition.created_at)
            .where(TicketTransition.ticket_id == ticket.id)
            .order_by(TicketTransition.id)
        )
    ]
    costs = await _costs(db, ticket.id) if is_owner else {}
    return times_from(moves, costs, is_owner=is_owner)


def times_from(
    moves: Sequence[tuple[State, datetime]], costs: dict[State, Decimal], *, is_owner: bool
) -> list[StageTime]:
    """Time per stage from the ticket's moves, oldest first, for the stages it has been in."""
    seconds: dict[State, float] = {}
    running: tuple[State, datetime] | None = None
    for index, (state, started) in enumerate(moves):
        if state not in TIMED:
            continue
        if index + 1 < len(moves):
            ended = moves[index + 1][1]
            seconds[state] = seconds.get(state, 0.0) + max((ended - started).total_seconds(), 0.0)
        else:
            seconds.setdefault(state, 0.0)
            running = (state, started)
    return [
        StageTime(
            state=state,
            label=LABELS[state],
            seconds=seconds[state],
            running_since=running[1] if running and running[0] is state else None,
            cost_usd=_cost(costs, state) if is_owner else None,
        )
        for state in TIMED
        if state in seconds
    ]


def _cost(costs: dict[State, Decimal], state: State) -> Decimal | None:
    return costs.get(state, Decimal(0)) if state in COST_STAGE.values() else None


async def _costs(db: AsyncSession, ticket_id: int) -> dict[State, Decimal]:
    rows = await db.execute(
        select(ModelCall.stage, func.sum(ModelCall.cost_usd))
        .where(ModelCall.ticket_id == ticket_id)
        .group_by(ModelCall.stage)
    )
    costs: dict[State, Decimal] = {}
    for stage, total in rows:
        state = COST_STAGE.get(stage)
        if state is not None:
            costs[state] = costs.get(state, Decimal(0)) + Decimal(total)
    return costs


async def acceptance_test(db: AsyncSession, ticket_id: int) -> AcceptanceTestOut | None:
    """The frozen acceptance test, or else the latest one tried (7.3)."""
    test = await db.scalar(
        select(AcceptanceTest)
        .where(AcceptanceTest.ticket_id == ticket_id)
        .order_by(AcceptanceTest.frozen.desc(), AcceptanceTest.version.desc())
        .limit(1)
    )
    if test is None:
        return None
    return AcceptanceTestOut(
        version=test.version,
        path=test.path,
        content=test.content,
        failed_on_original=test.failed_on_original,
        frozen=test.frozen,
        created_at=test.created_at,
    )


async def needs_owner_evidence(db: AsyncSession, ticket: Ticket) -> str | None:
    """While a ticket needs the owner, the evidence its Implement run gave (7.4a): the
    blocking test, or the schema or configuration change needed. The worker records it
    in an owner-only `needs_owner` event, written with the move; the move's own reason is
    the requester's plain sentence. Its `data` holds the evidence's kind, path and
    detail."""
    if ticket.state is not State.NEEDS_OWNER:
        return None
    return await db.scalar(
        select(TimelineEvent.message)
        .where(TimelineEvent.ticket_id == ticket.id, TimelineEvent.kind == "needs_owner")
        .order_by(TimelineEvent.id.desc())
        .limit(1)
    )
