"""The ticket lifecycle's rules: which moves are allowed, by whom, and when.

Pure logic with no database. `TRANSITIONS` is the table from spec section 8, written
in the same order so the two can be read side by side. `check_transition()` checks a
proposed move against a snapshot of the ticket and returns what the move changes, or
raises `TransitionNotAllowed`. The only caller that acts on the result is
`cuttlefish.lifecycle.transitions.transition()`.

Nothing here is specific to a request type (spec 10, *Ready for features*).
"""

from collections.abc import Callable
from dataclasses import dataclass, replace

from cuttlefish.lifecycle.states import STAGE_STATE, Actor, Stage, State


@dataclass(frozen=True)
class Counters:
    """The per-ticket counts the rules depend on."""

    attempts: int = 0  # implement-then-verify cycles used (7.4)
    rejections: int = 0  # rejections that count toward the limit (7.7)
    resubmissions: int = 0  # resubmissions after *Needs more info* (7.2)


@dataclass(frozen=True)
class Limits:
    """Owner-configurable limits (7.9). The real values come from the `settings` table.

    Rejections (7.7) and resubmissions (7.2) default to the spec's values. The spec
    sets no default for attempts; 3 is a starting guess for the owner to tune.
    """

    attempts: int = 3
    rejections: int = 2
    resubmissions: int = 2


@dataclass(frozen=True)
class TicketSnapshot:
    """What the rules need to know about a ticket."""

    state: State
    counters: Counters = Counters()
    limits: Limits = Limits()
    queued_for: Stage | None = None


@dataclass(frozen=True)
class TransitionPlan:
    """The outcome of an allowed move: the new state, queue stage and counters."""

    to_state: State
    queued_for: Stage | None
    counters: Counters
    fault: bool = False  # a move to *Failed* because the system couldn't run the work (7.4)


class TransitionNotAllowed(Exception):  # noqa: N818  (reads better at the raise site)
    """The proposed move isn't allowed for this ticket, actor or moment."""


# A guard returns why a move is refused right now, or None if it may go ahead.
type Guard = Callable[[TicketSnapshot], str | None]
type Effect = Callable[[Counters], Counters]


@dataclass(frozen=True)
class Move:
    from_states: frozenset[State]
    to_state: State
    actors: frozenset[Actor]
    queued_for: Stage | None = None  # set when to_state is QUEUED
    guard: Guard | None = None
    effect: Effect | None = None
    why: str = ""
    # A system fault (7.4): matched only when the caller says the move is one, and
    # then only moves marked so are. Kept apart so a fault can leave *Verifying* for
    # *Failed* without opening the last-attempt guard on the ordinary move.
    fault: bool = False


# --- Final states ------------------------------------------------------------------------

ALWAYS_FINAL = frozenset(
    {
        State.MERGED,
        State.NOT_MERGED,
        State.CANCELLED,
        State.FAILED,  # unless the owner retries it (7.9)
        State.REJECTED_FINAL,
        State.DUPLICATE,
        State.OUT_OF_SCOPE,
    }
)


def is_final(ticket: TicketSnapshot) -> bool:
    """Whether the ticket is closed. *Needs more info* is final once its limit is reached."""
    if ticket.state is State.NEEDS_MORE_INFO:
        return ticket.counters.resubmissions >= ticket.limits.resubmissions
    return ticket.state in ALWAYS_FINAL


# --- Guards ------------------------------------------------------------------------------


def _waiting_for(stage: Stage) -> Guard:
    def guard(ticket: TicketSnapshot) -> str | None:
        if ticket.queued_for is not stage:
            return f"the ticket is queued for {ticket.queued_for}, not {stage}"
        return None

    return guard


def _resubmissions_left(ticket: TicketSnapshot) -> str | None:
    if ticket.counters.resubmissions >= ticket.limits.resubmissions:
        return f"the resubmission limit ({ticket.limits.resubmissions}) has been reached"
    return None


def _attempts_left_after_this_one(ticket: TicketSnapshot) -> str | None:
    if ticket.counters.attempts + 1 >= ticket.limits.attempts:
        return f"this was the last attempt (limit {ticket.limits.attempts}); move to failed"
    return None


def _last_attempt(ticket: TicketSnapshot) -> str | None:
    if ticket.counters.attempts + 1 < ticket.limits.attempts:
        return f"attempts remain (limit {ticket.limits.attempts}); return to implementing"
    return None


def _rejections_left_after_this_one(ticket: TicketSnapshot) -> str | None:
    if ticket.counters.rejections + 1 >= ticket.limits.rejections:
        return f"this rejection reaches the limit ({ticket.limits.rejections}); reject finally"
    return None


def _last_rejection(ticket: TicketSnapshot) -> str | None:
    if ticket.counters.rejections + 1 < ticket.limits.rejections:
        return f"rejections remain (limit {ticket.limits.rejections}); queue it again"
    return None


def _cancellable(ticket: TicketSnapshot) -> str | None:
    if is_final(ticket):
        return "the ticket is already closed"
    return None


# --- Effects -----------------------------------------------------------------------------


def _resubmit(counters: Counters) -> Counters:
    # 7.2: only the resubmission is counted. The fresh tries at a failing test are
    # Specify's own count, kept by the harness; spend carries over.
    return replace(counters, resubmissions=counters.resubmissions + 1)


def _count_attempt(counters: Counters) -> Counters:
    return replace(counters, attempts=counters.attempts + 1)


def _count_rejection(counters: Counters) -> Counters:
    return replace(counters, rejections=counters.rejections + 1)


def _reset_attempts(counters: Counters) -> Counters:
    return replace(counters, attempts=0)


def _count_rejection_afresh(counters: Counters) -> Counters:
    # 7.7: a rejection counts toward its own limit, and the revision starts with a fresh
    # attempt count (spec 0.15).
    return replace(counters, rejections=counters.rejections + 1, attempts=0)


# --- The table (spec section 8) ----------------------------------------------------------

SYSTEM = frozenset({Actor.SYSTEM})
OWNER = frozenset({Actor.OWNER})
REQUESTER = frozenset({Actor.REQUESTER})
DECIDER = frozenset({Actor.REQUESTER, Actor.OWNER})  # who acts depends on the approval mode


def _from(*states: State) -> frozenset[State]:
    return frozenset(states)


TRANSITIONS: tuple[Move, ...] = (
    # Main path
    Move(_from(State.RECEIVED), State.TRIAGING, SYSTEM),
    Move(_from(State.TRIAGING), State.QUEUED, SYSTEM, Stage.SPECIFY, why="triaged actionable"),
    *(
        Move(_from(State.QUEUED), STAGE_STATE[stage], SYSTEM, guard=_waiting_for(stage))
        for stage in Stage
    ),
    Move(_from(State.SPECIFYING), State.IMPLEMENTING, SYSTEM, why="failing test written"),
    Move(_from(State.IMPLEMENTING), State.VERIFYING, SYSTEM),
    Move(
        _from(State.VERIFYING),
        State.IMPLEMENTING,
        SYSTEM,
        guard=_attempts_left_after_this_one,
        effect=_count_attempt,
        why="verification failed",
    ),
    Move(_from(State.VERIFYING), State.PREVIEW_READY, SYSTEM, why="all checks passed"),
    Move(
        _from(State.PREVIEW_READY),
        State.QUEUED,
        DECIDER,
        Stage.RE_VERIFY,
        why="approved",
    ),
    Move(_from(State.RE_VERIFYING), State.APPROVED, SYSTEM, why="re-verified"),
    Move(_from(State.APPROVED), State.MERGED, SYSTEM, why="pull request merged"),
    # Other exits
    Move(_from(State.TRIAGING), State.DUPLICATE, SYSTEM),
    Move(_from(State.TRIAGING), State.NEEDS_MORE_INFO, SYSTEM),
    Move(_from(State.TRIAGING), State.OUT_OF_SCOPE, SYSTEM),
    Move(
        _from(State.NEEDS_MORE_INFO),
        State.TRIAGING,
        REQUESTER,
        guard=_resubmissions_left,
        effect=_resubmit,
        why="requester resubmits (7.2)",
    ),
    Move(_from(State.SPECIFYING), State.NEEDS_MORE_INFO, SYSTEM, why="no failing test"),
    Move(_from(State.SPECIFYING), State.FAILED, SYSTEM, why="spend limit"),
    Move(_from(State.IMPLEMENTING), State.FAILED, SYSTEM, why="attempt or spend limit"),
    Move(_from(State.IMPLEMENTING), State.NEEDS_OWNER, SYSTEM, why="blocked, with evidence"),
    Move(
        _from(State.VERIFYING),
        State.FAILED,
        SYSTEM,
        guard=_last_attempt,
        effect=_count_attempt,
        why="verification failed on the last attempt",
    ),
    # The system can't run the ticket's work, in any agent stage (7.4).
    Move(
        _from(State.SPECIFYING, State.IMPLEMENTING, State.VERIFYING, State.RE_VERIFYING),
        State.FAILED,
        SYSTEM,
        why="the system can't run it (7.4)",
        fault=True,
    ),
    # Preview ready, and Expired (where the owner decides on the requester's behalf)
    Move(
        _from(State.PREVIEW_READY),
        State.QUEUED,
        DECIDER,
        Stage.IMPLEMENT,
        guard=_rejections_left_after_this_one,
        effect=_count_rejection_afresh,
        why='rejected: "fix is wrong"',
    ),
    Move(
        _from(State.PREVIEW_READY),
        State.QUEUED,
        DECIDER,
        Stage.SPECIFY,
        guard=_rejections_left_after_this_one,
        effect=_count_rejection_afresh,
        why='rejected: "misunderstood the bug"',
    ),
    Move(
        _from(State.PREVIEW_READY),
        State.REJECTED_FINAL,
        DECIDER,
        guard=_last_rejection,
        effect=_count_rejection,
        why="rejection limit reached",
    ),
    Move(_from(State.PREVIEW_READY), State.EXPIRED_NO_RESPONSE, SYSTEM, why="no decision"),
    Move(_from(State.EXPIRED_NO_RESPONSE), State.QUEUED, OWNER, Stage.RE_VERIFY, why="approved"),
    Move(
        _from(State.EXPIRED_NO_RESPONSE),
        State.QUEUED,
        OWNER,
        Stage.IMPLEMENT,
        guard=_rejections_left_after_this_one,
        effect=_count_rejection_afresh,
        why='rejected: "fix is wrong"',
    ),
    Move(
        _from(State.EXPIRED_NO_RESPONSE),
        State.QUEUED,
        OWNER,
        Stage.SPECIFY,
        guard=_rejections_left_after_this_one,
        effect=_count_rejection_afresh,
        why='rejected: "misunderstood the bug"',
    ),
    Move(
        _from(State.EXPIRED_NO_RESPONSE),
        State.REJECTED_FINAL,
        OWNER,
        guard=_last_rejection,
        effect=_count_rejection,
        why="rejection limit reached",
    ),
    # Re-verifying, Approved, Needs owner, Failed
    Move(_from(State.RE_VERIFYING), State.QUEUED, SYSTEM, Stage.IMPLEMENT, why="check failed"),
    Move(_from(State.RE_VERIFYING), State.NEEDS_OWNER, SYSTEM, why="can't be resolved"),
    Move(_from(State.APPROVED), State.NOT_MERGED, SYSTEM, why="pull request closed"),
    Move(_from(State.NEEDS_OWNER), State.QUEUED, OWNER, Stage.IMPLEMENT, why="sent back"),
    Move(
        _from(State.FAILED),
        State.QUEUED,
        OWNER,
        Stage.IMPLEMENT,
        effect=_reset_attempts,
        why="owner retries (7.9)",
    ),
    # A ticket that failed before its acceptance test was written (spend limit in
    # Specifying) is retried from Specify. Whoever retries picks the stage: the rules
    # allow both, as they can't see whether the ticket has a frozen test.
    Move(
        _from(State.FAILED),
        State.QUEUED,
        OWNER,
        Stage.SPECIFY,
        effect=_reset_attempts,
        why="owner retries before an acceptance test exists (7.9)",
    ),
    # A ticket that failed in Re-verifying goes back there; its approval stands (7.9).
    Move(
        _from(State.FAILED),
        State.QUEUED,
        OWNER,
        Stage.RE_VERIFY,
        why="owner retries a ticket that failed while re-verifying (7.9)",
    ),
    # Owner overrides a rejection's classification until the run starts (7.7). Which
    # queued tickets came from a rejection is the caller's to check; the rules only see
    # the stage the ticket waits for.
    Move(
        _from(State.QUEUED),
        State.QUEUED,
        OWNER,
        Stage.IMPLEMENT,
        guard=_waiting_for(Stage.SPECIFY),
        why="owner switches a rejection to implementing (7.7)",
    ),
    Move(
        _from(State.QUEUED),
        State.QUEUED,
        OWNER,
        Stage.SPECIFY,
        guard=_waiting_for(Stage.IMPLEMENT),
        why="owner switches a rejection to specifying (7.7)",
    ),
    # Owner overrides triage (7.2)
    Move(
        _from(State.DUPLICATE, State.OUT_OF_SCOPE, State.NEEDS_MORE_INFO),
        State.QUEUED,
        OWNER,
        Stage.SPECIFY,
        why="owner overrides triage",
    ),
    # Any non-final state before Approved -> Cancelled (by the owner)
    Move(
        _from(
            State.RECEIVED,
            State.TRIAGING,
            State.QUEUED,
            State.SPECIFYING,
            State.IMPLEMENTING,
            State.VERIFYING,
            State.PREVIEW_READY,
            State.RE_VERIFYING,
            State.NEEDS_MORE_INFO,
            State.NEEDS_OWNER,
            State.EXPIRED_NO_RESPONSE,
        ),
        State.CANCELLED,
        OWNER,
        guard=_cancellable,
        why="cancelled by the owner",
    ),
)


def _describe(state: State, queued_for: Stage | None) -> str:
    return f"queued, to {queued_for}" if queued_for else str(state)


def check_transition(
    ticket: TicketSnapshot,
    to_state: State,
    actor: Actor,
    queued_for: Stage | None = None,
    *,
    fault: bool = False,
) -> TransitionPlan:
    """Check a proposed move and return its outcome, or raise `TransitionNotAllowed`.

    `queued_for` names the stage when `to_state` is *Queued*, and must be None otherwise.
    `fault` says the move is to *Failed* because the system couldn't run the work (7.4).
    """
    target = _describe(to_state, queued_for)
    prefix = f"Can't move ticket from {_describe(ticket.state, ticket.queued_for)} to {target}"
    if (to_state is State.QUEUED) != (queued_for is not None):
        raise TransitionNotAllowed(f"{prefix}: a stage is needed exactly when queueing")

    moves = [
        move
        for move in TRANSITIONS
        if ticket.state in move.from_states
        and move.to_state is to_state
        and move.queued_for is queued_for
        and move.fault is fault
    ]
    if not moves:
        raise TransitionNotAllowed(f"{prefix}: not a move in the lifecycle")

    refusals: list[str] = []
    for move in moves:
        if actor not in move.actors:
            allowed = " or ".join(sorted(move.actors))
            refusals.append(f"only {allowed} can make it, not {actor}")
            continue
        refusal = move.guard(ticket) if move.guard else None
        if refusal:
            refusals.append(refusal)
            continue
        counters = move.effect(ticket.counters) if move.effect else ticket.counters
        return TransitionPlan(to_state, queued_for, counters, fault=fault)

    raise TransitionNotAllowed(f"{prefix}: {'; '.join(refusals)}")
