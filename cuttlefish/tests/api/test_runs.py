"""What the ticket page shows about a real run (3.9): stage times and costs, the
acceptance test and a blocked fix's evidence."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.api.runs import times_from
from cuttlefish.db.models import AcceptanceTest, ModelCall, TicketTransition, Visibility
from cuttlefish.lifecycle.states import Actor, Stage, State
from cuttlefish.lifecycle.transitions import transition
from cuttlefish.tracing import record_step
from cuttlefish.worker.agent import NEEDS_OWNER_REASON
from tests.api.test_controls import TO_NEEDS_OWNER
from tests.lifecycle.helpers import SYS, Step, new_ticket, walk

type Sessions = async_sessionmaker[AsyncSession]

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)

# After *Received* at T0, each move at this many seconds after T0.
RUN: list[tuple[Step, int]] = [
    ((State.TRIAGING, SYS), 1),
    ((State.QUEUED, SYS, Stage.SPECIFY), 3),
    ((State.SPECIFYING, SYS), 10),
    ((State.IMPLEMENTING, SYS), 70),
    ((State.VERIFYING, SYS), 100),
    ((State.IMPLEMENTING, SYS), 130),  # verification failed: back to implementing
]


async def _ticket_through(sessions: Sessions, run: list[tuple[Step, int]]) -> int:
    """A ticket moved through `run`, each move dated as given, so times are exact."""
    async with sessions() as session, session.begin():
        ticket = await walk(session, await new_ticket(session), [step for step, _ in run])
        ids = list(
            await session.scalars(
                select(TicketTransition.id)
                .where(TicketTransition.ticket_id == ticket.id)
                .order_by(TicketTransition.id)
            )
        )
        for transition_id, seconds in zip(ids, [0, *(s for _, s in run)], strict=True):
            await session.execute(
                update(TicketTransition)
                .where(TicketTransition.id == transition_id)
                .values(created_at=T0 + timedelta(seconds=seconds))
            )
        return ticket.id


async def _spend(sessions: Sessions, ticket_id: int, **by_stage: str) -> None:
    async with sessions() as session, session.begin():
        for stage, usd in by_stage.items():
            session.add(
                ModelCall(
                    ticket_id=ticket_id,
                    stage=stage,
                    model="fake",
                    input_tokens=1,
                    output_tokens=1,
                    cost_usd=Decimal(usd),
                    duration_ms=1,
                )
            )


async def test_the_owner_sees_the_time_and_cost_of_each_stage(
    owner: AsyncClient, session_factory: Sessions
) -> None:
    ticket_id = await _ticket_through(session_factory, RUN)
    await _spend(session_factory, ticket_id, triage="0.01", specify="0.50", implement="1.20")
    await _spend(session_factory, ticket_id, implement="0.30")

    stages = (await owner.get(f"/api/tickets/{ticket_id}")).json()["stages"]

    assert [
        (s["state"], s["seconds"], s["running_since"], s["cost_usd"] and Decimal(s["cost_usd"]))
        for s in stages
    ] == [
        ("triaging", 2.0, None, Decimal("0.01")),
        ("queued", 7.0, None, None),
        ("specifying", 60.0, None, Decimal("0.50")),
        # 30 s before verifying, and running again since the failed verification.
        ("implementing", 30.0, "2026-12-01T09:02:10Z", Decimal("1.50")),
        ("verifying", 30.0, None, None),
    ]
    assert stages[0]["label"] == "Triaging"


async def test_a_requester_sees_the_times_but_not_the_cost(
    requester: AsyncClient, session_factory: Sessions
) -> None:
    ticket_id = await _ticket_through(session_factory, RUN)
    await _spend(session_factory, ticket_id, specify="0.50")
    await _add_test(session_factory, ticket_id, 1, frozen=True)

    body = (await requester.get(f"/api/tickets/{ticket_id}")).json()

    assert [s["seconds"] for s in body["stages"]] == [2.0, 7.0, 60.0, 30.0, 30.0]
    assert all(s["cost_usd"] is None for s in body["stages"])
    assert body["acceptance_test"] is None


def test_a_finished_ticket_has_no_running_stage() -> None:
    at = [T0 + timedelta(seconds=s) for s in (0, 5, 65)]
    moves = [(State.RECEIVED, at[0]), (State.TRIAGING, at[1]), (State.OUT_OF_SCOPE, at[2])]

    stages = times_from(moves, {}, is_owner=True)

    assert [(s.state, s.seconds, s.running_since) for s in stages] == [(State.TRIAGING, 60.0, None)]


async def _add_test(sessions: Sessions, ticket_id: int, version: int, *, frozen: bool) -> None:
    async with sessions() as session, session.begin():
        session.add(
            AcceptanceTest(
                ticket_id=ticket_id,
                version=version,
                path=f"e2e/cuttlefish/ticket-{ticket_id}.spec.ts",
                content=f"// version {version}",
                sha256="0" * 64,
                base_commit="abc123",
                failed_on_original=True,
                frozen=frozen,
            )
        )


async def test_the_owner_sees_the_frozen_acceptance_test_over_later_tries(
    owner: AsyncClient, session_factory: Sessions
) -> None:
    ticket_id = await _ticket_through(session_factory, RUN)
    await _add_test(session_factory, ticket_id, 1, frozen=False)
    await _add_test(session_factory, ticket_id, 2, frozen=True)
    await _add_test(session_factory, ticket_id, 3, frozen=False)

    test = (await owner.get(f"/api/tickets/{ticket_id}")).json()["acceptance_test"]

    assert (test["version"], test["frozen"], test["content"]) == (2, True, "// version 2")
    assert test["failed_on_original"] is True


async def test_without_a_frozen_test_the_owner_sees_the_latest_try(
    owner: AsyncClient, session_factory: Sessions
) -> None:
    ticket_id = await _ticket_through(session_factory, RUN)
    await _add_test(session_factory, ticket_id, 1, frozen=False)
    await _add_test(session_factory, ticket_id, 2, frozen=False)

    test = (await owner.get(f"/api/tickets/{ticket_id}")).json()["acceptance_test"]

    assert (test["version"], test["frozen"]) == (2, False)


EVIDENCE = (
    "An existing test asserts the buggy behaviour: tests/tasks.test.ts. It expects the old "
    "date format."
)


async def _blocked_ticket(sessions: Sessions) -> int:
    """A ticket in *Needs owner* as the worker leaves it: a plain reason for the
    requester, and the evidence in an owner-only `needs_owner` event (#42)."""
    async with sessions() as session, session.begin():
        ticket = await walk(session, await new_ticket(session), TO_NEEDS_OWNER[:-1])
        await transition(session, ticket, State.NEEDS_OWNER, NEEDS_OWNER_REASON, Actor.SYSTEM)
        data = {"kind": "blocking_test", "path": "tests/tasks.test.ts", "detail": "..."}
        with record_step(session, ticket.id, "needs_owner", EVIDENCE, Visibility.OWNER, data):
            pass
        return ticket.id


async def test_the_owner_sees_a_blocked_tickets_evidence_while_it_waits(
    owner: AsyncClient, session_factory: Sessions
) -> None:
    ticket_id = await _blocked_ticket(session_factory)

    shown = (await owner.get(f"/api/tickets/{ticket_id}")).json()
    assert shown["needs_owner_evidence"] == EVIDENCE
    assert [entry["kind"] for entry in shown["timeline"]][-1] == "needs_owner"

    # Sent back, it no longer waits on the owner.
    await owner.post(f"/api/tickets/{ticket_id}/send-back", json={"note": "Test fixed"})
    assert (await owner.get(f"/api/tickets/{ticket_id}")).json()["needs_owner_evidence"] is None


async def test_a_requester_gets_no_evidence_field(
    requester: AsyncClient, session_factory: Sessions
) -> None:
    ticket_id = await _blocked_ticket(session_factory)
    shown = (await requester.get(f"/api/tickets/{ticket_id}")).json()
    assert shown["needs_owner_evidence"] is None
    assert "tests/tasks.test.ts" not in str(shown)  # not in the timeline or reasons either
