"""The Approval package's lifecycle rules (task 4.4): the owner's *Queued* → *Queued*
override of a rejection's route (spec 0.14), and a rejection's fresh attempt count
(spec 0.15)."""

import pytest

from cuttlefish.lifecycle.rules import (
    Counters,
    Limits,
    TicketSnapshot,
    TransitionNotAllowed,
    check_transition,
)
from cuttlefish.lifecycle.states import Actor, Stage, State

S, Q = State, Stage


def queued(stage: Stage) -> TicketSnapshot:
    return TicketSnapshot(S.QUEUED, Counters(rejections=1), Limits(), queued_for=stage)


@pytest.mark.parametrize(("start", "switch"), [(Q.IMPLEMENT, Q.SPECIFY), (Q.SPECIFY, Q.IMPLEMENT)])
def test_the_owner_switches_a_queued_ticket_to_the_other_stage(start: Stage, switch: Stage) -> None:
    plan = check_transition(queued(start), S.QUEUED, Actor.OWNER, switch)
    assert (plan.to_state, plan.queued_for) == (S.QUEUED, switch)
    assert plan.counters == Counters(rejections=1)  # the switch counts nothing


@pytest.mark.parametrize("stage", [Q.IMPLEMENT, Q.SPECIFY])
def test_switching_to_the_same_stage_is_refused(stage: Stage) -> None:
    with pytest.raises(TransitionNotAllowed, match="queued for"):
        check_transition(queued(stage), S.QUEUED, Actor.OWNER, stage)


@pytest.mark.parametrize("actor", [Actor.REQUESTER, Actor.SYSTEM])
def test_only_the_owner_switches(actor: Actor) -> None:
    with pytest.raises(TransitionNotAllowed, match="only owner"):
        check_transition(queued(Q.IMPLEMENT), S.QUEUED, actor, Q.SPECIFY)


def test_re_verifying_is_never_switched_to_or_from() -> None:
    with pytest.raises(TransitionNotAllowed):
        check_transition(queued(Q.RE_VERIFY), S.QUEUED, Actor.OWNER, Q.IMPLEMENT)
    with pytest.raises(TransitionNotAllowed):
        check_transition(queued(Q.IMPLEMENT), S.QUEUED, Actor.OWNER, Q.RE_VERIFY)


@pytest.mark.parametrize(
    ("state", "actor"),
    [(S.PREVIEW_READY, Actor.REQUESTER), (S.EXPIRED_NO_RESPONSE, Actor.OWNER)],
)
@pytest.mark.parametrize("stage", [Q.IMPLEMENT, Q.SPECIFY])
def test_a_rejection_counts_and_gives_the_revision_fresh_attempts(
    state: State, actor: Actor, stage: Stage
) -> None:
    used = TicketSnapshot(state, Counters(attempts=2), Limits())
    plan = check_transition(used, S.QUEUED, actor, stage)
    assert plan.counters == Counters(attempts=0, rejections=1)


def test_approval_keeps_the_attempt_count() -> None:
    used = TicketSnapshot(S.PREVIEW_READY, Counters(attempts=2), Limits())
    plan = check_transition(used, S.QUEUED, Actor.REQUESTER, Q.RE_VERIFY)
    assert plan.counters == Counters(attempts=2)
