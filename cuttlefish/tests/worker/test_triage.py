"""The triage loop (task 2.3, spec 7.2): one gateway call and one outcome per report."""

import json
from datetime import timedelta
from decimal import Decimal

import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.db.models import Ticket, TicketTransition, TimelineEvent
from cuttlefish.gateway.fake import FakeReply, FakeUsage
from cuttlefish.lifecycle.queue import enqueue
from cuttlefish.lifecycle.states import Actor, Stage, State
from cuttlefish.lifecycle.transitions import transition
from cuttlefish.worker.triage import SYSTEM, TRIAGE_SCHEMA, duplicate_candidates, triage_step
from tests.lifecycle.helpers import TO_PREVIEW_READY, new_ticket, walk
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
    assert call.request.effort == "low"
    system = str(call.request.system)
    assert system.startswith(SYSTEM)
    assert "- actionable: a plausible bug in the app." in system  # the type's triage rules
    prompt = str(call.request.messages[0]["content"])
    assert "(none)" in prompt  # no other tickets to duplicate
    assert '"title": "Due date lost"' in prompt.split("<report>")[1]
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


# --- Duplicates (7.2) --------------------------------------------------------------------


async def approved(
    sessions: async_sessionmaker[AsyncSession], title: str, *, days_ago: int = 0
) -> int:
    """A ticket approved `days_ago` days ago: resolved, its fix not merged yet."""
    async with sessions() as session, session.begin():
        ticket = await walk(session, await new_ticket(session, title), TO_PREVIEW_READY)
        ticket = await enqueue(session, ticket, Stage.RE_VERIFY, "Approved", Actor.REQUESTER)
        ticket = await transition(session, ticket, S.RE_VERIFYING, "Re-verify", Actor.SYSTEM)
        ticket = await transition(session, ticket, S.APPROVED, "Pull request opened", Actor.SYSTEM)
        await session.execute(
            update(TicketTransition)
            .where(TicketTransition.ticket_id == ticket.id)
            .values(created_at=func.now() - timedelta(days=days_ago))
        )
        return ticket.id


async def in_state(sessions: async_sessionmaker[AsyncSession], title: str, state: State) -> int:
    async with sessions() as session, session.begin():
        ticket = await new_ticket(session, title)
        ticket = await transition(session, ticket, S.TRIAGING, "Triage", Actor.SYSTEM)
        ticket = await transition(session, ticket, state, "Triaged", Actor.SYSTEM)
        return ticket.id


async def test_duplicates_are_open_tickets_and_recently_approved_ones(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    open_ticket = await in_state(session_factory, "Open: needs more info", S.NEEDS_MORE_INFO)
    await in_state(session_factory, "Closed: out of scope", S.OUT_OF_SCOPE)
    recent = await approved(session_factory, "Approved last week", days_ago=7)
    await approved(session_factory, "Approved two months ago", days_ago=60)
    new = await report(session_factory, "The new report")

    async with session_factory() as session:
        candidates = await duplicate_candidates(session, exclude=new)

    assert [(c["id"], c["title"]) for c in candidates] == [
        (recent, "Approved last week"),
        (open_ticket, "Open: needs more info"),
    ]
    assert candidates[0] == {
        "id": recent,
        "state": "approved",
        "title": "Approved last week",
        "page": "/tasks/12",
        "actual_result": "The due date is empty after saving",
    }


@pytest.mark.parametrize(("days_ago", "accepted"), [(7, True), (60, False)])
async def test_only_a_candidate_can_be_the_original(
    make_deps: MakeDeps,
    session_factory: async_sessionmaker[AsyncSession],
    days_ago: int,
    accepted: bool,
) -> None:
    original = await approved(session_factory, "Due date lost", days_ago=days_ago)
    ticket_id = await report(session_factory, "Saving drops the due date")
    deps, fake = make_deps({"triage": [answer("duplicate", "Same bug.", duplicate_of=original)]})

    await triage_step(deps, set())

    state = (await ticket(session_factory, ticket_id)).state
    assert state is (S.DUPLICATE if accepted else S.TRIAGING)
    prompt = str(fake.calls[0].request.messages[0]["content"])
    assert (f'"id": {original}' in prompt) is accepted


async def test_a_long_actual_result_is_shortened(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session, session.begin():
        long = await new_ticket(session, "Long report")
        long.intake = {**long.intake, "actual_result": "x" * 1000}
    new = await report(session_factory)
    async with session_factory() as session:
        [candidate] = await duplicate_candidates(session, exclude=new)
    assert len(candidate["actual_result"]) == 300
    assert candidate["actual_result"].endswith("…")


# --- Refusals and traces -----------------------------------------------------------------


async def test_a_refusal_is_recorded_for_the_owner(
    make_deps: MakeDeps, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    ticket_id = await report(session_factory)
    refusal = FakeReply(
        content=({"type": "text", "text": ""},),
        stop_reason="refusal",
        stop_details={"type": "refusal", "category": "general_harms", "explanation": None},
    )
    deps, _ = make_deps({"triage": [refusal]})

    await triage_step(deps, set())

    assert (await ticket(session_factory, ticket_id)).state is S.TRIAGING
    assert await failures(session_factory) == [
        "Triage's answer could not be used: the model declined to triage this report "
        "(general_harms)"
    ]


async def test_each_triage_is_the_root_of_its_own_trace(
    make_deps: MakeDeps,
    session_factory: async_sessionmaker[AsyncSession],
    spans: InMemorySpanExporter,
) -> None:
    ticket_id = await report(session_factory)
    deps, _ = make_deps(
        {"triage": [answer("needs_more_info", "Which page?"), answer("actionable")]}
    )
    await triage_step(deps, set())
    async with session_factory() as session, session.begin():
        resubmitted = await session.get_one(Ticket, ticket_id)
        await transition(session, resubmitted, S.TRIAGING, "Added the page", Actor.REQUESTER)
    await triage_step(deps, set())

    finished = spans.get_finished_spans()
    roots = [span for span in finished if span.parent is None]
    assert [(root.name, dict(root.attributes or {})) for root in roots] == [
        (
            "triage",
            {
                "cuttlefish.ticket_id": ticket_id,
                "cuttlefish.stage": "triage",
                "cuttlefish.run": run,
            },
        )
        for run in (1, 2)
    ]
    [first, second] = roots
    assert first.context is not None
    assert second.context is not None
    assert first.context.trace_id != second.context.trace_id
    # Each model call is a child of its triage's root span.
    calls = [span for span in finished if span.name.startswith("chat ")]
    assert [span.parent and span.parent.span_id for span in calls] == [
        first.context.span_id,
        second.context.span_id,
    ]
