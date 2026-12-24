"""The triage loop (task 2.3, spec 7.2): one gateway call and one outcome per report."""

import json
from decimal import Decimal

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.db.models import Ticket, TimelineEvent
from cuttlefish.gateway.fake import FakeReply, FakeUsage
from cuttlefish.lifecycle.states import Actor, Stage, State
from cuttlefish.lifecycle.transitions import transition
from cuttlefish.worker.triage import TRIAGE_SCHEMA, triage_step
from tests.lifecycle.helpers import new_ticket
from tests.worker.conftest import MakeDeps

S = State


def answer(
    outcome: str, reason: str = "A clear bug report.", duplicate_of: int | None = None
) -> FakeReply:
    text = json.dumps({"outcome": outcome, "reason": reason, "duplicate_of": duplicate_of})
    return FakeReply(content=({"type": "text", "text": text},), usage=FakeUsage(output_tokens=30))


async def report(sessions: async_sessionmaker[AsyncSession], title: str = "Due date lost") -> int:
    async with sessions() as session, session.begin():
        return (await new_ticket(session, title)).id


async def ticket(sessions: async_sessionmaker[AsyncSession], ticket_id: int) -> Ticket:
    async with sessions() as session:
        return await session.get_one(Ticket, ticket_id)


async def failures(sessions: async_sessionmaker[AsyncSession]) -> list[str]:
    async with sessions() as session:
        query = select(TimelineEvent.message).where(TimelineEvent.kind == "triage_failed")
        return list(await session.scalars(query))


async def test_an_actionable_report_is_queued_for_specify(
    make_deps: MakeDeps, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    ticket_id = await report(session_factory)
    deps, fake = make_deps({"triage": [answer("actionable", "The steps reproduce a bug.")]})

    assert await triage_step(deps, set())

    triaged = await ticket(session_factory, ticket_id)
    assert (triaged.state, triaged.queued_for) == (S.QUEUED, Stage.SPECIFY)
    assert triaged.triage_reason == "The steps reproduce a bug."
    [call] = fake.calls
    assert call.stage == "triage"
    assert call.max_tokens == 1000  # capped at the gateway's maximum in these tests
    assert call.request.output_config == {
        "format": {"type": "json_schema", "schema": TRIAGE_SCHEMA}
    }
    prompt = str(call.request.messages[0]["content"])
    assert "actionable: a plausible bug in the app" in prompt  # the type's triage rules
    assert "Due date lost" in prompt
    assert not await triage_step(deps, set())  # nothing left


@pytest.mark.parametrize(
    ("outcome", "state"),
    [("needs_more_info", S.NEEDS_MORE_INFO), ("out_of_scope", S.OUT_OF_SCOPE)],
)
async def test_other_outcomes(
    make_deps: MakeDeps,
    session_factory: async_sessionmaker[AsyncSession],
    outcome: str,
    state: State,
) -> None:
    ticket_id = await report(session_factory)
    deps, _ = make_deps({"triage": [answer(outcome, "Which page was it on?")]})
    await triage_step(deps, set())
    triaged = await ticket(session_factory, ticket_id)
    assert (triaged.state, triaged.triage_reason) == (state, "Which page was it on?")


async def test_a_duplicate_names_its_original(
    make_deps: MakeDeps, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    original = await report(session_factory, "Due date lost on save")
    async with session_factory() as session, session.begin():
        first = await session.get_one(Ticket, original)
        await transition(session, first, S.TRIAGING, "Triage", Actor.SYSTEM)
    copy = await report(session_factory, "Saving loses the due date")
    deps, fake = make_deps({"triage": [answer("duplicate", "Same as #1.", duplicate_of=original)]})

    await triage_step(deps, {original})

    triaged = await ticket(session_factory, copy)
    assert (triaged.state, triaged.duplicate_of_id) == (S.DUPLICATE, original)
    assert "Due date lost on save" in str(fake.calls[0].request.messages[0]["content"])


async def test_a_duplicate_of_no_open_ticket_is_not_accepted(
    make_deps: MakeDeps, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    ticket_id = await report(session_factory)
    deps, _ = make_deps({"triage": [answer("duplicate", "Same as #99.", duplicate_of=99)]})
    skip: set[int] = set()

    await triage_step(deps, skip)

    assert (await ticket(session_factory, ticket_id)).state is S.TRIAGING
    assert skip == {ticket_id}
    assert await failures(session_factory) == [
        "Triage named ticket 99 as the original, which isn't an open ticket"
    ]


async def test_an_unusable_answer_leaves_the_ticket_for_the_owner(
    make_deps: MakeDeps, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    ticket_id = await report(session_factory)
    garbled = FakeReply(content=({"type": "text", "text": "I think it's a bug"},))
    deps, fake = make_deps({"triage": [garbled]})
    skip: set[int] = set()

    assert await triage_step(deps, skip)
    assert not await triage_step(deps, skip)  # not tried again until a restart

    assert (await ticket(session_factory, ticket_id)).state is S.TRIAGING
    assert len(fake.calls) == 1
    [message] = await failures(session_factory)
    assert message.startswith("Triage's answer could not be used")


async def test_a_call_over_budget_is_not_made(
    make_deps: MakeDeps, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    ticket_id = await report(session_factory)
    async with session_factory() as session, session.begin():
        await session.execute(update(Ticket).values(spend_limit_usd=Decimal("0")))
    deps, fake = make_deps({"triage": [answer("actionable")]})

    await triage_step(deps, set())

    assert fake.calls == []
    assert (await ticket(session_factory, ticket_id)).state is S.TRIAGING
    [message] = await failures(session_factory)
    assert message.startswith("Triage stopped")


async def test_a_resubmission_is_triaged_again(
    make_deps: MakeDeps, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    ticket_id = await report(session_factory)
    async with session_factory() as session, session.begin():
        resubmitted = await session.get_one(Ticket, ticket_id)
        resubmitted = await transition(session, resubmitted, S.TRIAGING, "Triage", Actor.SYSTEM)
        resubmitted = await transition(
            session, resubmitted, S.NEEDS_MORE_INFO, "Vague", Actor.SYSTEM
        )
        await transition(session, resubmitted, S.TRIAGING, "Added the steps", Actor.REQUESTER)
    deps, _ = make_deps({"triage": [answer("actionable")]})

    await triage_step(deps, set())

    assert (await ticket(session_factory, ticket_id)).state is S.QUEUED
