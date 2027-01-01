"""Tests for the lifecycle rules (pure logic, no database).

`SECTION_8` is transcribed from spec section 8 independently of `TRANSITIONS`, so a
mistake in the table shows up as a difference between the two.
"""

import itertools

import pytest

from cuttlefish.lifecycle.rules import (
    TRANSITIONS,
    Counters,
    Limits,
    TicketSnapshot,
    TransitionNotAllowed,
    check_transition,
    is_final,
)
from cuttlefish.lifecycle.states import STAGE_STATE, Actor, Stage, State

S, Q = State, Stage
SYS, REQ, OWN = Actor.SYSTEM, Actor.REQUESTER, Actor.OWNER
LIMITS = Limits(attempts=3, rejections=2, resubmissions=2)

type Key = tuple[State, State, Stage | None, Actor]

SECTION_8: set[Key] = {
    # Main path
    (S.RECEIVED, S.TRIAGING, None, SYS),
    (S.TRIAGING, S.QUEUED, Q.SPECIFY, SYS),
    (S.QUEUED, S.SPECIFYING, None, SYS),
    (S.QUEUED, S.IMPLEMENTING, None, SYS),
    (S.QUEUED, S.RE_VERIFYING, None, SYS),
    (S.SPECIFYING, S.IMPLEMENTING, None, SYS),
    (S.IMPLEMENTING, S.VERIFYING, None, SYS),
    (S.VERIFYING, S.IMPLEMENTING, None, SYS),
    (S.VERIFYING, S.PREVIEW_READY, None, SYS),
    (S.PREVIEW_READY, S.QUEUED, Q.RE_VERIFY, REQ),
    (S.PREVIEW_READY, S.QUEUED, Q.RE_VERIFY, OWN),
    (S.RE_VERIFYING, S.APPROVED, None, SYS),
    (S.APPROVED, S.MERGED, None, SYS),
    # Other exits
    (S.TRIAGING, S.DUPLICATE, None, SYS),
    (S.TRIAGING, S.NEEDS_MORE_INFO, None, SYS),
    (S.TRIAGING, S.OUT_OF_SCOPE, None, SYS),
    (S.NEEDS_MORE_INFO, S.TRIAGING, None, REQ),
    (S.SPECIFYING, S.NEEDS_MORE_INFO, None, SYS),
    (S.SPECIFYING, S.FAILED, None, SYS),
    (S.IMPLEMENTING, S.FAILED, None, SYS),
    (S.IMPLEMENTING, S.NEEDS_OWNER, None, SYS),
    (S.VERIFYING, S.FAILED, None, SYS),
    *(
        (S.PREVIEW_READY, to, stage, actor)
        for to, stage in [
            (S.QUEUED, Q.IMPLEMENT),
            (S.QUEUED, Q.SPECIFY),
            (S.REJECTED_FINAL, None),
        ]
        for actor in (REQ, OWN)
    ),
    (S.PREVIEW_READY, S.EXPIRED_NO_RESPONSE, None, SYS),
    # Expired, no response: as Preview ready, decided by the owner
    (S.EXPIRED_NO_RESPONSE, S.QUEUED, Q.RE_VERIFY, OWN),
    (S.EXPIRED_NO_RESPONSE, S.QUEUED, Q.IMPLEMENT, OWN),
    (S.EXPIRED_NO_RESPONSE, S.QUEUED, Q.SPECIFY, OWN),
    (S.EXPIRED_NO_RESPONSE, S.REJECTED_FINAL, None, OWN),
    # Owner overrides a rejection's classification (7.7)
    (S.QUEUED, S.QUEUED, Q.IMPLEMENT, OWN),
    (S.QUEUED, S.QUEUED, Q.SPECIFY, OWN),
    (S.RE_VERIFYING, S.QUEUED, Q.IMPLEMENT, SYS),
    (S.RE_VERIFYING, S.FAILED, None, SYS),
    (S.RE_VERIFYING, S.NEEDS_OWNER, None, SYS),
    (S.APPROVED, S.NOT_MERGED, None, SYS),
    (S.NEEDS_OWNER, S.QUEUED, Q.IMPLEMENT, OWN),
    (S.FAILED, S.QUEUED, Q.IMPLEMENT, OWN),
    (S.FAILED, S.QUEUED, Q.SPECIFY, OWN),
    (S.FAILED, S.QUEUED, Q.RE_VERIFY, OWN),
    # Owner overrides triage
    (S.DUPLICATE, S.QUEUED, Q.SPECIFY, OWN),
    (S.OUT_OF_SCOPE, S.QUEUED, Q.SPECIFY, OWN),
    (S.NEEDS_MORE_INFO, S.QUEUED, Q.SPECIFY, OWN),
    # Any non-final state before Approved -> Cancelled
    *(
        (state, S.CANCELLED, None, OWN)
        for state in (
            S.RECEIVED,
            S.TRIAGING,
            S.QUEUED,
            S.SPECIFYING,
            S.IMPLEMENTING,
            S.VERIFYING,
            S.PREVIEW_READY,
            S.RE_VERIFYING,
            S.NEEDS_MORE_INFO,
            S.NEEDS_OWNER,
            S.EXPIRED_NO_RESPONSE,
        )
    ),
}

# The system can't run the ticket's work (7.4): moves made with `fault=True`.
SYSTEM_FAULTS: set[Key] = {
    (state, S.FAILED, None, SYS)
    for state in (S.SPECIFYING, S.IMPLEMENTING, S.VERIFYING, S.RE_VERIFYING)
}
# Section 8 moves that exist only as system faults.
FAULT_ONLY: set[Key] = {(S.RE_VERIFYING, S.FAILED, None, SYS)}


def snapshot(
    state: State,
    *,
    queued_for: Stage | None = None,
    attempts: int = 0,
    rejections: int = 0,
    resubmissions: int = 0,
) -> TicketSnapshot:
    counters = Counters(attempts=attempts, rejections=rejections, resubmissions=resubmissions)
    return TicketSnapshot(state=state, counters=counters, limits=LIMITS, queued_for=queued_for)


def snapshot_allowing(key: Key) -> TicketSnapshot:
    """A ticket for which the move in `key` passes its guard."""
    from_state, to_state, stage, _ = key
    queued_for = None
    if from_state is S.QUEUED and to_state is S.QUEUED:  # an override: from the other stage
        queued_for = Q.SPECIFY if stage is Q.IMPLEMENT else Q.IMPLEMENT
    elif from_state is S.QUEUED:
        stages = [each for each, state in STAGE_STATE.items() if state is to_state]
        queued_for = stages[0] if stages else Q.SPECIFY
    last_attempt = (from_state, to_state) == (S.VERIFYING, S.FAILED)
    last_rejection = to_state is S.REJECTED_FINAL
    return snapshot(
        from_state,
        queued_for=queued_for,
        attempts=LIMITS.attempts - 1 if last_attempt else 0,
        rejections=LIMITS.rejections - 1 if last_rejection else 0,
    )


def all_keys() -> list[Key]:
    targets: list[tuple[State, Stage | None]] = [(s, None) for s in State]
    targets += [(S.QUEUED, stage) for stage in Stage]
    return [
        (from_state, to_state, stage, actor)
        for from_state, (to_state, stage), actor in itertools.product(State, targets, Actor)
    ]


# --- The table matches the spec ---------------------------------------------------------


def _table(*, fault: bool) -> set[Key]:
    return {
        (from_state, move.to_state, move.queued_for, actor)
        for move in TRANSITIONS
        if move.fault is fault
        for from_state in move.from_states
        for actor in move.actors
    }


def test_table_matches_section_8() -> None:
    table = _table(fault=False) | _table(fault=True)
    assert table - SECTION_8 == set(), "in the table but not the spec"
    assert SECTION_8 - table == set(), "in the spec but not the table"
    assert _table(fault=True) == SYSTEM_FAULTS
    assert SECTION_8 - _table(fault=False) == FAULT_ONLY


@pytest.mark.parametrize("key", sorted(SECTION_8, key=str), ids=str)
def test_every_move_in_the_spec_is_allowed(key: Key) -> None:
    _, to_state, stage, actor = key
    fault = key in FAULT_ONLY
    plan = check_transition(snapshot_allowing(key), to_state, actor, stage, fault=fault)
    assert (plan.to_state, plan.queued_for, plan.fault) == (to_state, stage, fault)


@pytest.mark.parametrize("key", sorted(SYSTEM_FAULTS, key=str), ids=str)
def test_a_system_fault_fails_the_ticket_whatever_its_counters(key: Key) -> None:
    from_state, to_state, _, actor = key
    for attempts in range(LIMITS.attempts):
        plan = check_transition(
            snapshot(from_state, attempts=attempts), to_state, actor, fault=True
        )
        assert (plan.to_state, plan.fault, plan.counters.attempts) == (S.FAILED, True, attempts)
    with pytest.raises(TransitionNotAllowed, match="only system"):
        check_transition(snapshot(from_state), to_state, OWN, fault=True)


def test_every_other_move_is_refused() -> None:
    """Every (from, to, stage, actor) not in section 8 is refused, whatever the counters."""
    # A fresh ticket, and one with every counter at or next to its limit.
    counter_sets = [Counters(), Counters(attempts=2, rejections=1, resubmissions=2)]
    refused = 0
    for key in all_keys():
        if key in SECTION_8:
            continue
        from_state, to_state, stage, actor = key
        for counters, queued_for in itertools.product(counter_sets, (None, *Stage)):
            ticket = TicketSnapshot(from_state, counters, LIMITS, queued_for)
            with pytest.raises(TransitionNotAllowed):
                check_transition(ticket, to_state, actor, stage)
        refused += 1
    assert refused > 1000  # the check really ran over the whole space


def test_only_the_system_fault_moves_can_be_made_as_faults() -> None:
    refused = 0
    for key in all_keys():
        if key in SYSTEM_FAULTS:
            continue
        from_state, to_state, stage, actor = key
        with pytest.raises(TransitionNotAllowed):
            check_transition(snapshot(from_state), to_state, actor, stage, fault=True)
        refused += 1
    assert refused > 1000


# --- Guards and effects -----------------------------------------------------------------


def test_queued_ticket_only_enters_the_stage_it_waits_for() -> None:
    ticket = snapshot(S.QUEUED, queued_for=Q.IMPLEMENT)
    assert check_transition(ticket, S.IMPLEMENTING, SYS).to_state is S.IMPLEMENTING
    with pytest.raises(TransitionNotAllowed, match="queued for implement, not specify"):
        check_transition(ticket, S.SPECIFYING, SYS)


def test_failed_verify_counts_an_attempt_and_returns_to_implementing() -> None:
    plan = check_transition(snapshot(S.VERIFYING, attempts=0), S.IMPLEMENTING, SYS)
    assert plan.counters.attempts == 1
    with pytest.raises(TransitionNotAllowed, match="attempts remain"):
        check_transition(snapshot(S.VERIFYING, attempts=0), S.FAILED, SYS)


def test_failed_verify_on_the_last_attempt_fails_the_ticket() -> None:
    last = snapshot(S.VERIFYING, attempts=LIMITS.attempts - 1)
    with pytest.raises(TransitionNotAllowed, match="last attempt"):
        check_transition(last, S.IMPLEMENTING, SYS)
    assert check_transition(last, S.FAILED, SYS).counters.attempts == LIMITS.attempts


def test_rejection_below_the_limit_queues_the_ticket_again() -> None:
    plan = check_transition(snapshot(S.PREVIEW_READY), S.QUEUED, REQ, Q.IMPLEMENT)
    assert plan.counters.rejections == 1
    with pytest.raises(TransitionNotAllowed, match="rejections remain"):
        check_transition(snapshot(S.PREVIEW_READY), S.REJECTED_FINAL, REQ)


def test_rejection_reaching_the_limit_is_final() -> None:
    last = snapshot(S.PREVIEW_READY, rejections=LIMITS.rejections - 1)
    for stage in (Q.IMPLEMENT, Q.SPECIFY):
        with pytest.raises(TransitionNotAllowed, match="reaches the limit"):
            check_transition(last, S.QUEUED, OWN, stage)
    plan = check_transition(last, S.REJECTED_FINAL, OWN)
    assert plan.counters.rejections == LIMITS.rejections


def test_approval_does_not_count_as_a_rejection() -> None:
    last = snapshot(S.PREVIEW_READY, rejections=LIMITS.rejections - 1)
    plan = check_transition(last, S.QUEUED, REQ, Q.RE_VERIFY)
    assert plan.counters.rejections == LIMITS.rejections - 1


def test_resubmission_counts_and_changes_nothing_else() -> None:
    ticket = snapshot(S.NEEDS_MORE_INFO, resubmissions=1)
    plan = check_transition(ticket, S.TRIAGING, REQ)
    assert plan.counters == Counters(attempts=0, rejections=0, resubmissions=2)


def test_needs_more_info_is_final_at_the_resubmission_limit() -> None:
    at_limit = snapshot(S.NEEDS_MORE_INFO, resubmissions=LIMITS.resubmissions)
    assert is_final(at_limit)
    assert not is_final(snapshot(S.NEEDS_MORE_INFO, resubmissions=LIMITS.resubmissions - 1))
    with pytest.raises(TransitionNotAllowed, match="resubmission limit"):
        check_transition(at_limit, S.TRIAGING, REQ)
    with pytest.raises(TransitionNotAllowed, match="already closed"):
        check_transition(at_limit, S.CANCELLED, OWN)


def test_owner_can_override_triage_even_at_the_resubmission_limit() -> None:
    at_limit = snapshot(S.NEEDS_MORE_INFO, resubmissions=LIMITS.resubmissions)
    assert check_transition(at_limit, S.QUEUED, OWN, Q.SPECIFY).queued_for is Q.SPECIFY


def test_retrying_a_failed_ticket_resets_attempts() -> None:
    plan = check_transition(snapshot(S.FAILED, attempts=3), S.QUEUED, OWN, Q.IMPLEMENT)
    assert plan.counters.attempts == 0


def test_a_ticket_that_failed_in_specify_can_be_retried_from_specify() -> None:
    plan = check_transition(snapshot(S.FAILED), S.QUEUED, OWN, Q.SPECIFY)
    assert (plan.queued_for, plan.counters.attempts) == (Q.SPECIFY, 0)
    with pytest.raises(TransitionNotAllowed, match="only owner"):
        check_transition(snapshot(S.FAILED), S.QUEUED, SYS, Q.SPECIFY)


def test_a_ticket_that_failed_in_re_verify_can_be_retried_from_re_verify() -> None:
    plan = check_transition(snapshot(S.FAILED, attempts=1), S.QUEUED, OWN, Q.RE_VERIFY)
    assert plan.queued_for is Q.RE_VERIFY


def test_sending_back_from_needs_owner_keeps_attempts() -> None:
    plan = check_transition(snapshot(S.NEEDS_OWNER, attempts=2), S.QUEUED, OWN, Q.IMPLEMENT)
    assert plan.counters.attempts == 2


def test_failed_re_verify_does_not_count_an_attempt() -> None:
    plan = check_transition(snapshot(S.RE_VERIFYING, attempts=1), S.QUEUED, SYS, Q.IMPLEMENT)
    assert plan.counters.attempts == 1


# --- Errors -----------------------------------------------------------------------------


def test_wrong_actor_is_named_in_the_error() -> None:
    with pytest.raises(TransitionNotAllowed, match="only owner can make it, not requester"):
        check_transition(snapshot(S.FAILED), S.QUEUED, REQ, Q.IMPLEMENT)


def test_unknown_move_says_so() -> None:
    with pytest.raises(TransitionNotAllowed, match="from received to merged: not a move"):
        check_transition(snapshot(S.RECEIVED), S.MERGED, SYS)


@pytest.mark.parametrize(
    ("to_state", "stage"),
    [(S.QUEUED, None), (S.TRIAGING, Q.SPECIFY)],
)
def test_a_stage_is_needed_exactly_when_queueing(to_state: State, stage: Stage | None) -> None:
    ticket = snapshot(S.RECEIVED if to_state is S.TRIAGING else S.TRIAGING)
    with pytest.raises(TransitionNotAllowed, match="stage is needed exactly when queueing"):
        check_transition(ticket, to_state, SYS, stage)


@pytest.mark.parametrize("state", [S.APPROVED, S.MERGED, S.FAILED, S.DUPLICATE])
def test_cannot_cancel_after_approval_or_once_closed(state: State) -> None:
    with pytest.raises(TransitionNotAllowed):
        check_transition(snapshot(state), S.CANCELLED, OWN)
