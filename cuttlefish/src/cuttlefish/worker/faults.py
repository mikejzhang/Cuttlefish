"""When the system can't run a ticket's work (spec 7.4).

The agent loop retries a ticket whose round raised: the ticket stays in its stage and
the next round resumes it from its checkpoint. `FaultWatch` bounds that. After each
failed round it notes where the ticket's work has got to: its state, its attempts and
its stage run's latest checkpoint. If that hasn't changed for the owner's
`system_fault_minutes` (7.9), the ticket moves to *Failed* with `fault=True`, and the
last error goes to the owner in a `stage_failed` event.

Progress is the checkpoint, not the timeline: a node that fails part-way may record
tool calls each time it repeats, but its checkpoint is only saved once it finishes.

The clock is the worker's own, so a restarted worker starts counting again. The queue
waits behind the ticket meanwhile: tickets are still worked on one at a time (7.4).
"""

# LangGraph ships without type information, so its calls look partly unknown.
# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from sqlalchemy import select

from cuttlefish.db.models import Ticket, Visibility
from cuttlefish.harness.checkpoints import checkpoint_config
from cuttlefish.harness.stage import thread_id
from cuttlefish.lifecycle.settings import load_owner_settings
from cuttlefish.lifecycle.states import AGENT_STATES, Actor, State
from cuttlefish.lifecycle.transitions import transition
from cuttlefish.tracing import record_step
from cuttlefish.worker.agent import IMPLEMENT, SPECIFY, StageSpec, WorkerDeps, run_number

__all__ = ["SYSTEM_FAULT_REASON", "FaultWatch", "fail_for_system_fault"]

logger = logging.getLogger(__name__)

# What the requester reads (section 8); the owner gets the error in an owner-only event.
SYSTEM_FAULT_REASON = (
    "We couldn't work on this because of a problem on our side. "
    "The app's developer has the details and can try again."
)
ERROR_CHARS = 2_000  # of the error's text kept for the owner

# The stage run each agent state belongs to. Re-verifying has none yet (milestone 4).
_STAGES: dict[State, StageSpec] = {
    State.SPECIFYING: SPECIFY,
    State.IMPLEMENTING: IMPLEMENT,
    State.VERIFYING: IMPLEMENT,
}

type Progress = tuple[State, int, str | None]


@dataclass
class FaultWatch:
    """Tracks how long the ticket in an agent stage has failed without progress."""

    clock: Callable[[], float] = time.monotonic
    _ticket_id: int | None = field(default=None, init=False)
    _progress: Progress | None = field(default=None, init=False)
    _since: float = field(default=0.0, init=False)

    def reset(self) -> None:
        """A round finished without an error."""
        self._ticket_id = self._progress = None

    async def after_error(self, deps: WorkerDeps, error: BaseException) -> bool:
        """Note a failed round. Returns True if it failed the ticket."""
        now = self.clock()
        found = await _progress(deps)
        if found is None:
            self.reset()  # no ticket in an agent stage: nothing to give up on
            return False
        ticket_id, progress = found
        if (ticket_id, progress) != (self._ticket_id, self._progress):
            self._ticket_id, self._progress, self._since = ticket_id, progress, now
            return False
        async with deps.sessions() as session:
            minutes = (await load_owner_settings(session)).system_fault_minutes
        if now - self._since < minutes * 60:
            return False
        failed = await fail_for_system_fault(deps, ticket_id, error, minutes)
        self.reset()
        return failed


async def _progress(deps: WorkerDeps) -> tuple[int, Progress] | None:
    """The ticket in an agent stage, and how far its work has got."""
    async with deps.sessions() as session:
        ticket = await session.scalar(
            select(Ticket).where(Ticket.state.in_(AGENT_STATES)).order_by(Ticket.id).limit(1)
        )
        if ticket is None:
            return None
        spec = _STAGES.get(ticket.state)
        run = await run_number(session, ticket.id, spec) if spec else 0
    checkpoint = None
    if spec is not None:
        saved = await deps.checkpointer.aget_tuple(
            checkpoint_config(thread_id(ticket.id, spec.name, run))
        )
        checkpoint = saved.checkpoint["id"] if saved else None
    return ticket.id, (ticket.state, ticket.attempts, checkpoint)


async def fail_for_system_fault(
    deps: WorkerDeps, ticket_id: int, error: BaseException, minutes: int
) -> bool:
    """Move the ticket to *Failed* as a system fault, with the error for the owner.
    Returns False if it had already left its agent stage."""
    async with deps.sessions() as session, session.begin():
        ticket = await session.get_one(Ticket, ticket_id)
        state = ticket.state
        if state not in AGENT_STATES:
            return False
        await transition(
            session, ticket, State.FAILED, SYSTEM_FAULT_REASON, Actor.SYSTEM, fault=True
        )
        text = (str(error) or type(error).__name__)[:ERROR_CHARS]
        summary = f"The system couldn't run this ticket's work for {minutes} minutes: {text}"
        spec = _STAGES.get(state)
        data = {
            "stage": spec.name if spec else "re_verify",
            "outcome": "system_fault",
            "error_type": type(error).__name__,
            "error": text,
        }
        with record_step(session, ticket_id, "stage_failed", summary, Visibility.OWNER, data):
            pass
    logger.error("Ticket %s failed: %s", ticket_id, summary)
    return True
