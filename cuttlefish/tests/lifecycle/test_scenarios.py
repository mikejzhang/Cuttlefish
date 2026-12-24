"""Lifecycle scenarios: tickets driven through the spec's flows (task 1.7).

Each scenario uses only the lifecycle's own functions (`create_ticket`, `transition`,
`enqueue`, `claim_next`), with no agent, and ends by checking the ticket's full
recorded history against the flow in the spec. The comments name the spec section.
"""

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from cuttlefish.db.models import OwnerSettings, Ticket
from cuttlefish.lifecycle.queue import claim_next, enqueue
from cuttlefish.lifecycle.rules import TransitionNotAllowed
from cuttlefish.lifecycle.states import Stage, State
from cuttlefish.lifecycle.transitions import transition
from tests.lifecycle.helpers import OWN, REQ, SYS, history, new_ticket, row_counts

S = State


async def claim(session: AsyncSession, expected: Ticket) -> Ticket:
    """Take the next ticket from the queue, which must be `expected`."""
    claimed = await claim_next(session)
    assert claimed is not None, "nothing was claimed"
    assert claimed.id == expected.id
    return claimed


async def move(session: AsyncSession, ticket: Ticket, *steps: tuple[State, str]) -> Ticket:
    """Make system moves, each with a reason."""
    for to_state, reason in steps:
        ticket = await transition(session, ticket, to_state, reason, SYS)
    return ticket


async def triaged_and_claimed(session: AsyncSession) -> Ticket:
    """A new report, triaged actionable and taken into Specifying."""
    ticket = await new_ticket(session)
    ticket = await move(session, ticket, (S.TRIAGING, "Triage started"))
    ticket = await enqueue(session, ticket, Stage.SPECIFY, "Actionable", SYS)
    return await claim(session, ticket)


async def to_preview_ready(session: AsyncSession, ticket: Ticket) -> Ticket:
    """From Specifying or Implementing to Preview ready, passing verification first time."""
    if ticket.state is S.SPECIFYING:
        ticket = await move(session, ticket, (S.IMPLEMENTING, "Failing test written"))
    return await move(
        session,
        ticket,
        (S.VERIFYING, "Change made"),
        (S.PREVIEW_READY, "All four checks passed"),
    )


PATH_TO_PREVIEW = [
    (None, S.RECEIVED),
    (S.RECEIVED, S.TRIAGING),
    (S.TRIAGING, S.QUEUED),
    (S.QUEUED, S.SPECIFYING),
    (S.SPECIFYING, S.IMPLEMENTING),
    (S.IMPLEMENTING, S.VERIFYING),
    (S.VERIFYING, S.PREVIEW_READY),
]


async def test_happy_path_to_merged(db_session: AsyncSession) -> None:
    """Section 8, main path."""
    ticket = await to_preview_ready(db_session, await triaged_and_claimed(db_session))
    ticket = await enqueue(db_session, ticket, Stage.RE_VERIFY, "Approved", REQ)
    ticket = await claim(db_session, ticket)
    assert ticket.state is S.RE_VERIFYING
    ticket = await move(
        db_session,
        ticket,
        (S.APPROVED, "Rebased and re-verified; pull request opened"),
        (S.MERGED, "Pull request merged"),
    )

    assert await history(db_session, ticket.id) == [
        *PATH_TO_PREVIEW,
        (S.PREVIEW_READY, S.QUEUED),
        (S.QUEUED, S.RE_VERIFYING),
        (S.RE_VERIFYING, S.APPROVED),
        (S.APPROVED, S.MERGED),
    ]
    assert (ticket.attempts, ticket.rejections) == (0, 0)


async def test_failed_verification_retries_then_passes(db_session: AsyncSession) -> None:
    """7.5: a failed verify returns to Implementing and counts one attempt."""
    ticket = await triaged_and_claimed(db_session)
    ticket = await move(
        db_session,
        ticket,
        (S.IMPLEMENTING, "Failing test written"),
        (S.VERIFYING, "Change made"),
        (S.IMPLEMENTING, "Existing suite failed"),
    )
    ticket = await to_preview_ready(db_session, ticket)
    assert ticket.attempts == 1


async def test_rejections_up_to_rejected_final(db_session: AsyncSession) -> None:
    """7.7: two rejections (default), by either route, end in Rejected (final)."""
    ticket = await to_preview_ready(db_session, await triaged_and_claimed(db_session))

    # 1st: "the fix is wrong" -> back to Implementing, the acceptance test stays frozen.
    ticket = await enqueue(db_session, ticket, Stage.IMPLEMENT, "Fix is wrong", REQ)
    ticket = await to_preview_ready(db_session, await claim(db_session, ticket))
    assert ticket.rejections == 1

    # 2nd reaches the limit: it can't be queued again, so it's final.
    with pytest.raises(TransitionNotAllowed, match="reaches the limit"):
        await enqueue(db_session, ticket, Stage.SPECIFY, "Misunderstood the bug", REQ)
    ticket = await transition(db_session, ticket, S.REJECTED_FINAL, "Misunderstood", REQ)

    assert ticket.rejections == 2
    assert (await history(db_session, ticket.id))[-4:] == [
        (S.QUEUED, S.IMPLEMENTING),
        (S.IMPLEMENTING, S.VERIFYING),
        (S.VERIFYING, S.PREVIEW_READY),
        (S.PREVIEW_READY, S.REJECTED_FINAL),
    ]


async def test_misunderstood_bug_goes_back_to_specifying(db_session: AsyncSession) -> None:
    """7.7: "you misunderstood the bug" re-specifies, through the queue."""
    ticket = await to_preview_ready(db_session, await triaged_and_claimed(db_session))
    ticket = await enqueue(db_session, ticket, Stage.SPECIFY, "Misunderstood the bug", OWN)
    ticket = await claim(db_session, ticket)
    assert (ticket.state, ticket.rejections) == (S.SPECIFYING, 1)


async def test_anything_else_rejection_does_not_count(db_session: AsyncSession) -> None:
    """7.7: an "anything else" comment leaves the ticket in Preview ready, uncounted.

    The comment, its classification and the owner flag are recorded by the Approval
    work package (milestone 4). For the lifecycle it means no transition at all.
    """
    ticket = await to_preview_ready(db_session, await triaged_and_claimed(db_session))
    before = await history(db_session, ticket.id)

    # "Anything else": no move is made. The owner dismisses it; the requester decides again.
    await db_session.refresh(ticket)
    assert (ticket.state, ticket.rejections) == (S.PREVIEW_READY, 0)
    assert await history(db_session, ticket.id) == before

    # Two real rejections are still needed to reach Rejected (final).
    ticket = await enqueue(db_session, ticket, Stage.IMPLEMENT, "Fix is wrong", REQ)
    ticket = await to_preview_ready(db_session, await claim(db_session, ticket))
    assert ticket.rejections == 1


async def test_resubmission_up_to_the_needs_more_info_limit(db_session: AsyncSession) -> None:
    """7.2, 7.3: resubmitting keeps the ticket; after 2, another Needs more info is final."""
    ticket = await new_ticket(db_session)
    ticket = await move(
        db_session, ticket, (S.TRIAGING, "Triage started"), (S.NEEDS_MORE_INFO, "No steps")
    )

    # 1st resubmission, then Specify can't write a failing test (7.3).
    ticket = await transition(db_session, ticket, S.TRIAGING, "Added the steps", REQ)
    ticket = await enqueue(db_session, ticket, Stage.SPECIFY, "Actionable", SYS)
    ticket = await claim(db_session, ticket)
    ticket = await move(db_session, ticket, (S.NEEDS_MORE_INFO, "Couldn't reproduce"))

    # 2nd resubmission, then triage asks again.
    ticket = await transition(db_session, ticket, S.TRIAGING, "Added the page", REQ)
    ticket = await move(db_session, ticket, (S.NEEDS_MORE_INFO, "Still unclear"))

    assert ticket.resubmissions == 2
    with pytest.raises(TransitionNotAllowed, match="resubmission limit"):
        await transition(db_session, ticket, S.TRIAGING, "One more try", REQ)
    with pytest.raises(TransitionNotAllowed, match="already closed"):
        await transition(db_session, ticket, S.CANCELLED, "Close it", OWN)

    assert await history(db_session, ticket.id) == [
        (None, S.RECEIVED),
        (S.RECEIVED, S.TRIAGING),
        (S.TRIAGING, S.NEEDS_MORE_INFO),
        (S.NEEDS_MORE_INFO, S.TRIAGING),
        (S.TRIAGING, S.QUEUED),
        (S.QUEUED, S.SPECIFYING),
        (S.SPECIFYING, S.NEEDS_MORE_INFO),
        (S.NEEDS_MORE_INFO, S.TRIAGING),
        (S.TRIAGING, S.NEEDS_MORE_INFO),
    ]


async def test_needs_owner_sent_back(db_session: AsyncSession) -> None:
    """7.4a: the owner sends a blocked ticket back; attempts carry over."""
    ticket = await triaged_and_claimed(db_session)
    ticket = await move(
        db_session,
        ticket,
        (S.IMPLEMENTING, "Failing test written"),
        (S.VERIFYING, "Change made"),
        (S.IMPLEMENTING, "Existing test asserts the bug"),
        (S.NEEDS_OWNER, "tests/tasks.test.ts asserts the buggy due date"),
    )
    # Needs owner doesn't hold the agent.
    assert await claim_next(db_session) is None
    ticket = await enqueue(db_session, ticket, Stage.IMPLEMENT, "Changed the blocking test", OWN)
    ticket = await claim(db_session, ticket)
    assert (ticket.state, ticket.attempts) == (S.IMPLEMENTING, 1)


async def test_needs_owner_closed_by_the_owner(db_session: AsyncSession) -> None:
    """7.4a: the owner can close a blocked ticket instead."""
    ticket = await triaged_and_claimed(db_session)
    ticket = await move(
        db_session,
        ticket,
        (S.IMPLEMENTING, "Failing test written"),
        (S.NEEDS_OWNER, "Needs a schema change"),
    )
    ticket = await transition(db_session, ticket, S.CANCELLED, "Fixed by hand in #12", OWN)
    assert ticket.state is S.CANCELLED


async def test_failed_then_retried(db_session: AsyncSession) -> None:
    """7.4, 7.9: the attempt limit fails a ticket; a retry resets its attempts."""
    ticket = await triaged_and_claimed(db_session)
    ticket = await move(db_session, ticket, (S.IMPLEMENTING, "Failing test written"))
    for attempt in range(1, 3):
        ticket = await move(
            db_session, ticket, (S.VERIFYING, "Change made"), (S.IMPLEMENTING, "Check failed")
        )
        assert ticket.attempts == attempt
    ticket = await move(db_session, ticket, (S.VERIFYING, "Change made"))
    with pytest.raises(TransitionNotAllowed, match="last attempt"):
        await move(db_session, ticket, (S.IMPLEMENTING, "Check failed"))
    ticket = await move(db_session, ticket, (S.FAILED, "Check failed on the last attempt"))
    assert (ticket.state, ticket.attempts) == (S.FAILED, 3)

    # Only the owner retries; the ticket returns through the queue with attempts reset.
    with pytest.raises(TransitionNotAllowed, match="only owner"):
        await enqueue(db_session, ticket, Stage.IMPLEMENT, "Try again", REQ)
    ticket = await enqueue(db_session, ticket, Stage.IMPLEMENT, "Raised the limit", OWN)
    ticket = await claim(db_session, ticket)
    assert (ticket.state, ticket.attempts) == (S.IMPLEMENTING, 0)


async def test_failed_on_spend_from_implementing(db_session: AsyncSession) -> None:
    """7.4: the spend limit stops a ticket while it is implementing."""
    ticket = await triaged_and_claimed(db_session)
    ticket = await move(
        db_session,
        ticket,
        (S.IMPLEMENTING, "Failing test written"),
        (S.FAILED, "Spend limit reached"),
    )
    assert ticket.state is S.FAILED


async def test_cancelling_the_ticket_holding_the_agent_frees_the_queue(
    db_session: AsyncSession,
) -> None:
    """7.9: the owner cancels a ticket in progress; the next ticket is taken."""
    first = await triaged_and_claimed(db_session)
    second = await new_ticket(db_session, "Second bug")
    second = await move(db_session, second, (S.TRIAGING, "Triage started"))
    second = await enqueue(db_session, second, Stage.SPECIFY, "Actionable", SYS)
    assert await claim_next(db_session) is None  # first holds the agent

    await transition(db_session, first, S.CANCELLED, "Reported by mistake", OWN)
    await claim(db_session, second)


async def test_cancel_from_waiting_states(db_session: AsyncSession) -> None:
    """Section 8: any non-final state before Approved can be cancelled by the owner."""
    queued = await new_ticket(db_session, "Queued")
    queued = await move(db_session, queued, (S.TRIAGING, "Triage started"))
    queued = await enqueue(db_session, queued, Stage.SPECIFY, "Actionable", SYS)
    queued = await transition(db_session, queued, S.CANCELLED, "Duplicate of #3", OWN)
    assert (queued.state, queued.queued_for, queued.queued_at) == (S.CANCELLED, None, None)

    received = await new_ticket(db_session, "Received")
    with pytest.raises(TransitionNotAllowed, match="only owner"):
        await transition(db_session, received, S.CANCELLED, "Never mind", REQ)
    await transition(db_session, received, S.CANCELLED, "Spam", OWN)


async def test_no_cancel_after_approval(db_session: AsyncSession) -> None:
    ticket = await to_preview_ready(db_session, await triaged_and_claimed(db_session))
    ticket = await enqueue(db_session, ticket, Stage.RE_VERIFY, "Approved", REQ)
    ticket = await claim(db_session, ticket)
    ticket = await move(db_session, ticket, (S.APPROVED, "Pull request opened"))
    with pytest.raises(TransitionNotAllowed):
        await transition(db_session, ticket, S.CANCELLED, "Changed my mind", OWN)
    ticket = await move(db_session, ticket, (S.NOT_MERGED, "Closed: superseded"))
    assert ticket.state is S.NOT_MERGED


async def test_expiry_then_the_owner_decides(db_session: AsyncSession) -> None:
    """7.7: no decision in time -> Expired, no response; the owner decides instead."""
    ticket = await to_preview_ready(db_session, await triaged_and_claimed(db_session))
    ticket = await move(db_session, ticket, (S.EXPIRED_NO_RESPONSE, "No decision in 7 days"))

    with pytest.raises(TransitionNotAllowed, match="only owner"):
        await enqueue(db_session, ticket, Stage.RE_VERIFY, "Approved late", REQ)
    ticket = await enqueue(db_session, ticket, Stage.RE_VERIFY, "Approved for requester", OWN)
    ticket = await claim(db_session, ticket)
    ticket = await move(db_session, ticket, (S.APPROVED, "Re-verified"))

    assert (await history(db_session, ticket.id))[-4:] == [
        (S.PREVIEW_READY, S.EXPIRED_NO_RESPONSE),
        (S.EXPIRED_NO_RESPONSE, S.QUEUED),
        (S.QUEUED, S.RE_VERIFYING),
        (S.RE_VERIFYING, S.APPROVED),
    ]


async def test_expired_ticket_rejected_by_the_owner(db_session: AsyncSession) -> None:
    ticket = await to_preview_ready(db_session, await triaged_and_claimed(db_session))
    ticket = await move(db_session, ticket, (S.EXPIRED_NO_RESPONSE, "No decision in 7 days"))
    ticket = await enqueue(db_session, ticket, Stage.IMPLEMENT, "Fix is wrong", OWN)
    assert ticket.rejections == 1


async def test_re_verify_fails_back_to_implementing_or_needs_owner(
    db_session: AsyncSession,
) -> None:
    """7.7: after approval, a failed re-verify returns to Implementing or Needs owner."""
    ticket = await to_preview_ready(db_session, await triaged_and_claimed(db_session))
    ticket = await enqueue(db_session, ticket, Stage.RE_VERIFY, "Approved", REQ)
    ticket = await claim(db_session, ticket)
    ticket = await enqueue(db_session, ticket, Stage.IMPLEMENT, "Rebase conflict", SYS)
    ticket = await claim(db_session, ticket)
    assert (ticket.state, ticket.attempts) == (S.IMPLEMENTING, 0)

    ticket = await to_preview_ready(db_session, ticket)
    ticket = await enqueue(db_session, ticket, Stage.RE_VERIFY, "Approved again", REQ)
    ticket = await claim(db_session, ticket)
    ticket = await move(db_session, ticket, (S.NEEDS_OWNER, "Needs a migration"))
    assert ticket.state is S.NEEDS_OWNER


async def test_owner_overrides_triage(db_session: AsyncSession) -> None:
    """7.2: the owner can send a ticket triaged out to Specify."""
    for outcome in (S.DUPLICATE, S.OUT_OF_SCOPE, S.NEEDS_MORE_INFO):
        ticket = await new_ticket(db_session, f"Triaged {outcome}")
        ticket = await move(db_session, ticket, (S.TRIAGING, "Triage started"), (outcome, "Hm"))
        with pytest.raises(TransitionNotAllowed, match="only owner"):
            await enqueue(db_session, ticket, Stage.SPECIFY, "It is a bug", REQ)
        ticket = await enqueue(db_session, ticket, Stage.SPECIFY, "It is a real bug", OWN)
        assert ticket.state is S.QUEUED


async def test_paused_pipeline_keeps_accepting_and_queueing(db_session: AsyncSession) -> None:
    """7.9: while paused, reports are triaged and queued, but nothing is taken."""
    await db_session.execute(update(OwnerSettings).values(paused=True))
    ticket = await new_ticket(db_session)
    ticket = await move(db_session, ticket, (S.TRIAGING, "Triage started"))
    ticket = await enqueue(db_session, ticket, Stage.SPECIFY, "Actionable", SYS)
    assert await claim_next(db_session) is None

    await db_session.execute(update(OwnerSettings).values(paused=False))
    await claim(db_session, ticket)


async def test_every_transition_has_a_timeline_event(db_session: AsyncSession) -> None:
    """Section 8 and 7.8: every state change is recorded and shown on the timeline."""
    await test_happy_path_to_merged(db_session)
    tickets, transitions, events = await row_counts(db_session)
    assert tickets == 1
    assert transitions == events == len(PATH_TO_PREVIEW) + 4


async def test_spend_limit_reached_while_specifying(db_session: AsyncSession) -> None:
    """7.4: the spend limit applies in Specify too; 7.9: the owner retries from Specify,
    since there is no acceptance test to implement against yet."""
    ticket = await triaged_and_claimed(db_session)
    ticket = await move(db_session, ticket, (S.FAILED, "Spend limit reached"))
    # Failed doesn't hold the agent.
    assert await claim_next(db_session) is None
    ticket = await enqueue(db_session, ticket, Stage.SPECIFY, "Raised the limit", OWN)
    ticket = await claim(db_session, ticket)
    assert ticket.state is S.SPECIFYING

    assert await history(db_session, ticket.id) == [
        (None, S.RECEIVED),
        (S.RECEIVED, S.TRIAGING),
        (S.TRIAGING, S.QUEUED),
        (S.QUEUED, S.SPECIFYING),
        (S.SPECIFYING, S.FAILED),
        (S.FAILED, S.QUEUED),
        (S.QUEUED, S.SPECIFYING),
    ]
