"""What the requester and the owner each read when a stage ends as *Needs owner* or
*Failed* (#42; spec 7.4a, section 8). The requester gets a plain sentence as the move's
reason; the technical summary and its facts go into an owner-only event, written in
the same transaction."""

from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.db.models import Ticket, TicketTransition, TimelineEvent, Visibility
from cuttlefish.gateway.fake import FakeReply, FakeUsage
from cuttlefish.lifecycle.states import State
from cuttlefish.sandbox import FULL_SUITE
from cuttlefish.worker.agent import FAILED_REASON, NEEDS_OWNER_REASON, agent_step
from tests.harness.conftest import reply, tool_use
from tests.harness.fakes import FakeBackend, verify_result
from tests.worker.conftest import MakeDeps
from tests.worker.test_agent import (
    DETAIL,
    FINISH_FIX,
    FIX,
    SPECIFY_REPLIES,
    set_owner,
    ticket,
)
from tests.worker.test_agent import (
    queued as queued,
)

S = State
BLOCKING_TEST = "tests/app.test.ts"
ESCALATE = reply(
    tool_use("escalate_to_owner", kind="blocking_test", path=BLOCKING_TEST, detail=DETAIL)
)
REFUSAL = FakeReply(
    content=({"type": "text", "text": "I can't continue."},),
    stop_reason="refusal",
    stop_details={"type": "refusal", "category": "cyber", "explanation": None},
    usage=FakeUsage(input_tokens=100, output_tokens=5),
)


async def events(
    sessions: async_sessionmaker[AsyncSession], ticket_id: int, visibility: Visibility
) -> list[TimelineEvent]:
    async with sessions() as session:
        query = select(TimelineEvent).where(
            TimelineEvent.ticket_id == ticket_id, TimelineEvent.visibility == visibility
        )
        return list(await session.scalars(query.order_by(TimelineEvent.id)))


async def last_reason(sessions: async_sessionmaker[AsyncSession], ticket_id: int) -> str:
    async with sessions() as session:
        reason = await session.scalar(
            select(TicketTransition.reason)
            .where(TicketTransition.ticket_id == ticket_id)
            .order_by(TicketTransition.id.desc())
            .limit(1)
        )
    assert reason is not None
    return reason


def requester_text(found: list[TimelineEvent]) -> str:
    return "\n".join(event.message for event in found)


async def test_needs_owner_gives_the_requester_a_plain_reason_and_the_owner_the_evidence(
    make_deps: MakeDeps, session_factory: async_sessionmaker[AsyncSession], queued: int
) -> None:
    deps, _ = make_deps({"specify": SPECIFY_REPLIES, "implement": [ESCALATE]})
    await agent_step(deps)
    await agent_step(deps)

    assert (await ticket(session_factory, queued)).state is S.NEEDS_OWNER
    assert await last_reason(session_factory, queued) == NEEDS_OWNER_REASON
    shown = requester_text(await events(session_factory, queued, Visibility.REQUESTER))
    assert f"Needs owner: {NEEDS_OWNER_REASON}" in shown
    assert BLOCKING_TEST not in shown
    assert DETAIL not in shown

    [evidence] = [
        event
        for event in await events(session_factory, queued, Visibility.OWNER)
        if event.kind == "needs_owner"
    ]
    assert evidence.data == {"kind": "blocking_test", "path": BLOCKING_TEST, "detail": DETAIL}
    assert evidence.message == (
        f"An existing test asserts the buggy behaviour: {BLOCKING_TEST}. {DETAIL}"
    )


async def test_a_refused_escalation_records_no_evidence(
    make_deps: MakeDeps, session_factory: async_sessionmaker[AsyncSession], queued: int
) -> None:
    # src/app.ts isn't protected, so the agent could change it itself: not accepted.
    refused = reply(
        tool_use("escalate_to_owner", kind="config_change", path="src/app.ts", detail=DETAIL)
    )
    deps, _ = make_deps({"specify": SPECIFY_REPLIES, "implement": [refused, FIX, FINISH_FIX]})
    await agent_step(deps)
    await agent_step(deps)

    assert (await ticket(session_factory, queued)).state is S.PREVIEW_READY
    kinds = [event.kind for event in await events(session_factory, queued, Visibility.OWNER)]
    assert "tool_run" in kinds  # the refused call is still in the owner's timeline
    assert "needs_owner" not in kinds


async def _out_of_budget(deps: Any, sessions: async_sessionmaker[AsyncSession], stage: str) -> None:
    if stage == "implement":
        await agent_step(deps)  # Specify first, with money left
    async with sessions() as session, session.begin():
        await session.execute(update(Ticket).values(spend_limit_usd=Decimal("0")))
    await agent_step(deps)


@pytest.mark.parametrize("stage", ["specify", "implement"])
async def test_running_out_of_budget_keeps_the_amounts_for_the_owner(
    make_deps: MakeDeps,
    session_factory: async_sessionmaker[AsyncSession],
    queued: int,
    stage: str,
) -> None:
    deps, _ = make_deps({"specify": SPECIFY_REPLIES, "implement": [FIX, FINISH_FIX]})
    await _out_of_budget(deps, session_factory, stage)

    assert (await ticket(session_factory, queued)).state is S.FAILED
    assert await last_reason(session_factory, queued) == FAILED_REASON
    shown = requester_text(await events(session_factory, queued, Visibility.REQUESTER))
    assert "spend limit" not in shown
    assert "$" not in shown
    [failed] = [
        event
        for event in await events(session_factory, queued, Visibility.OWNER)
        if event.kind == "stage_failed"
    ]
    assert failed.message.startswith("Stopped before a model call that could exceed")
    assert failed.data["stage"] == stage
    assert failed.data["outcome"] == "out_of_budget"
    assert failed.data["limit_usd"] == "0.000000"
    assert set(failed.data) >= {"spent_usd", "worst_case_usd"}


async def test_using_up_the_attempts_keeps_the_failed_checks_for_the_owner(
    make_deps: MakeDeps,
    session_factory: async_sessionmaker[AsyncSession],
    backend: FakeBackend,
    queued: int,
) -> None:
    await set_owner(session_factory, attempt_limit=2)
    for _ in range(2):
        backend.script.verify_results.append(
            verify_result(failing=[FULL_SUITE], protected=["tests/app.test.ts"])
        )
    deps, _ = make_deps({"specify": SPECIFY_REPLIES, "implement": [FIX, FINISH_FIX, FINISH_FIX]})
    await agent_step(deps)
    await agent_step(deps)

    assert (await ticket(session_factory, queued)).state is S.FAILED
    assert await last_reason(session_factory, queued) == FAILED_REASON
    shown = requester_text(await events(session_factory, queued, Visibility.REQUESTER))
    assert "Verification failed on the last attempt" not in shown
    [failed] = [
        event
        for event in await events(session_factory, queued, Visibility.OWNER)
        if event.kind == "stage_failed"
    ]
    assert failed.data == {
        "stage": "implement",
        "outcome": "attempts_exhausted",
        "attempts": 2,
        "attempt_limit": 2,
        "failed_checks": [FULL_SUITE],
        "protected_paths_changed": ["tests/app.test.ts"],
    }
    assert failed.message.startswith("Verification failed on the last attempt (2 of 2)")


async def test_a_refusal_keeps_its_category_for_the_owner(
    make_deps: MakeDeps, session_factory: async_sessionmaker[AsyncSession], queued: int
) -> None:
    deps, _ = make_deps({"specify": [REFUSAL]})
    await agent_step(deps)

    assert (await ticket(session_factory, queued)).state is S.FAILED
    shown = requester_text(await events(session_factory, queued, Visibility.REQUESTER))
    assert "cyber" not in shown
    assert "declined" not in shown
    [failed] = [
        event
        for event in await events(session_factory, queued, Visibility.OWNER)
        if event.kind == "stage_failed"
    ]
    assert failed.data == {
        "stage": "specify",
        "outcome": "model_stopped",
        "stop_reason": "refusal",
        "refusal_category": "cyber",
    }


async def test_other_outcomes_keep_their_reason_and_add_no_owner_event(
    make_deps: MakeDeps, session_factory: async_sessionmaker[AsyncSession], queued: int
) -> None:
    deps, _ = make_deps({"specify": SPECIFY_REPLIES, "implement": [FIX, FINISH_FIX]})
    await agent_step(deps)
    await agent_step(deps)

    assert await last_reason(session_factory, queued) == "All four checks passed."
    kinds = {event.kind for event in await events(session_factory, queued, Visibility.OWNER)}
    assert kinds.isdisjoint({"needs_owner", "stage_failed"})
