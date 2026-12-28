"""The owner's controls (7.9) and the requester's resubmission (7.2), task 3.8.

Tickets are put in place through the lifecycle (`walk`), as the worker would move them.
"""

from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.db.models import (
    AcceptanceTest,
    ModelCall,
    OwnerSettings,
    Ticket,
    TicketTransition,
)
from cuttlefish.lifecycle.states import Actor, Stage, State
from cuttlefish.lifecycle.transitions import transition
from tests.api.conftest import OWNER_ID, sign_in
from tests.lifecycle.helpers import (
    BUG_REPORT,
    SYS,
    TO_PREVIEW_READY,
    TO_QUEUED,
    Step,
    new_ticket,
    walk,
)

TO_FAILED: list[Step] = [*TO_QUEUED, (State.SPECIFYING, SYS), (State.FAILED, SYS)]
TO_NEEDS_OWNER: list[Step] = [
    *TO_QUEUED,
    (State.SPECIFYING, SYS),
    (State.IMPLEMENTING, SYS),
    (State.NEEDS_OWNER, SYS),
]
TO_IMPLEMENTING: list[Step] = [*TO_QUEUED, (State.SPECIFYING, SYS), (State.IMPLEMENTING, SYS)]
TO_NEEDS_MORE_INFO: list[Step] = [(State.TRIAGING, SYS), (State.NEEDS_MORE_INFO, SYS)]
BACK_AGAIN: list[Step] = [(State.TRIAGING, Actor.REQUESTER), (State.NEEDS_MORE_INFO, SYS)]
# Two resubmissions, the default limit (7.2): this *Needs more info* is final.
TO_CLOSED: list[Step] = [*TO_NEEDS_MORE_INFO, *BACK_AGAIN, *BACK_AGAIN]

type Sessions = async_sessionmaker[AsyncSession]


async def _sign_in_as(client: AsyncClient, sub: str) -> int:
    """Sign in, returning the user's id."""
    assert (await sign_in(client, sub=sub, name=sub.title())).status_code == 303
    return (await client.get("/api/me")).json()["id"]


async def _ticket_in(sessions: Sessions, steps: list[Step], requester_id: int | None = None) -> int:
    async with sessions() as session, session.begin():
        ticket = await new_ticket(session)
        ticket.requester_id = requester_id
        return (await walk(session, ticket, steps)).id


async def _load(sessions: Sessions, ticket_id: int) -> Ticket:
    async with sessions() as session:
        ticket = await session.get(Ticket, ticket_id)
        assert ticket is not None
        return ticket


async def _last_transition(sessions: Sessions, ticket_id: int) -> TicketTransition:
    async with sessions() as session:
        latest = await session.scalar(
            select(TicketTransition)
            .where(TicketTransition.ticket_id == ticket_id)
            .order_by(TicketTransition.id.desc())
            .limit(1)
        )
        assert latest is not None
        return latest


async def _freeze_a_test(sessions: Sessions, ticket_id: int) -> None:
    async with sessions() as session, session.begin():
        session.add(
            AcceptanceTest(
                ticket_id=ticket_id,
                version=1,
                path="e2e/cuttlefish/ticket.spec.ts",
                content="test('due date is kept', ...)",
                sha256="0" * 64,
                base_commit="abc123",
                failed_on_original=True,
                frozen=True,
            )
        )


async def _spend(sessions: Sessions, ticket_id: int, usd: str) -> None:
    async with sessions() as session, session.begin():
        session.add(
            ModelCall(
                ticket_id=ticket_id,
                stage="specify",
                model="fake",
                input_tokens=1,
                output_tokens=1,
                cost_usd=Decimal(usd),
                duration_ms=1,
            )
        )


# --- Pause -------------------------------------------------------------------------------


async def test_the_owner_pauses_and_unpauses_and_everyone_sees_it(
    client: AsyncClient, session_factory: Sessions
) -> None:
    await _sign_in_as(client, OWNER_ID)
    assert (await client.put("/api/pipeline", json={"paused": True})).json() == {"paused": True}
    async with session_factory() as session:
        assert await session.scalar(select(OwnerSettings.paused)) is True

    await _sign_in_as(client, "requester-1")
    assert (await client.get("/api/pipeline")).json() == {"paused": True}
    assert (await client.put("/api/pipeline", json={"paused": False})).status_code == 403

    await _sign_in_as(client, OWNER_ID)
    assert (await client.put("/api/pipeline", json={"paused": False})).json() == {"paused": False}
    assert (await client.get("/api/pipeline")).json() == {"paused": False}


async def test_controls_take_json_only(owner: AsyncClient, session_factory: Sessions) -> None:
    """A cross-site form can't send JSON, so it can't pause the pipeline either."""
    response = await owner.put(
        "/api/pipeline", content='{"paused": true}', headers={"Content-Type": "text/plain"}
    )
    assert response.status_code == 422
    async with session_factory() as session:
        assert await session.scalar(select(OwnerSettings.paused)) is False


# --- Cancel ------------------------------------------------------------------------------


async def test_the_owner_cancels_a_ticket_in_progress_with_a_reason(
    owner: AsyncClient, session_factory: Sessions
) -> None:
    ticket_id = await _ticket_in(session_factory, TO_IMPLEMENTING)

    response = await owner.post(
        f"/api/tickets/{ticket_id}/cancel", json={"reason": "Fixed by hand"}
    )

    assert response.status_code == 200
    assert response.json() == {"id": ticket_id, "state": "cancelled"}
    latest = await _last_transition(session_factory, ticket_id)
    assert (latest.to_state, latest.actor, latest.reason) == (
        State.CANCELLED,
        Actor.OWNER,
        "Fixed by hand",
    )


async def test_a_final_ticket_cant_be_cancelled(
    owner: AsyncClient, session_factory: Sessions
) -> None:
    ticket_id = await _ticket_in(session_factory, [(State.TRIAGING, SYS), (State.DUPLICATE, SYS)])

    response = await owner.post(f"/api/tickets/{ticket_id}/cancel", json={"reason": "Tidy up"})

    assert response.status_code == 409
    assert "duplicate" in response.json()["detail"]
    assert (await _load(session_factory, ticket_id)).state is State.DUPLICATE


@pytest.mark.parametrize("body", [{}, {"reason": ""}, {"reason": "   "}])
async def test_cancelling_needs_a_reason(
    owner: AsyncClient, session_factory: Sessions, body: dict[str, str]
) -> None:
    ticket_id = await _ticket_in(session_factory, TO_IMPLEMENTING)
    assert (await owner.post(f"/api/tickets/{ticket_id}/cancel", json=body)).status_code == 422
    assert (await _load(session_factory, ticket_id)).state is State.IMPLEMENTING


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("cancel", {"reason": "No"}),
        ("retry", {}),
        ("send-back", {"note": "No"}),
        ("override-triage", {"reason": "No"}),
    ],
)
async def test_only_the_owner_has_the_owners_controls(
    requester: AsyncClient, session_factory: Sessions, path: str, body: dict[str, str]
) -> None:
    ticket_id = await _ticket_in(session_factory, TO_FAILED)
    assert (await requester.post(f"/api/tickets/{ticket_id}/{path}", json=body)).status_code == 403
    assert (await _load(session_factory, ticket_id)).state is State.FAILED


async def test_an_unknown_ticket_is_404(owner: AsyncClient) -> None:
    response = await owner.post("/api/tickets/999999/cancel", json={"reason": "Gone"})
    assert response.status_code == 404


# --- Retry -------------------------------------------------------------------------------


async def test_retrying_a_ticket_without_an_acceptance_test_goes_back_to_specify(
    owner: AsyncClient, session_factory: Sessions
) -> None:
    ticket_id = await _ticket_in(session_factory, TO_FAILED)

    response = await owner.post(f"/api/tickets/{ticket_id}/retry", json={})

    assert response.json() == {"id": ticket_id, "state": "queued"}
    ticket = await _load(session_factory, ticket_id)
    assert (ticket.state, ticket.queued_for, ticket.attempts) == (State.QUEUED, Stage.SPECIFY, 0)
    latest = await _last_transition(session_factory, ticket_id)
    assert (latest.actor, latest.reason) == (Actor.OWNER, "Retried by the owner")


async def test_retrying_a_ticket_with_a_frozen_test_goes_back_to_implement_with_the_note(
    owner: AsyncClient, session_factory: Sessions
) -> None:
    ticket_id = await _ticket_in(session_factory, TO_FAILED)
    await _freeze_a_test(session_factory, ticket_id)

    note = "The date picker is in src/tasks/date.ts"
    response = await owner.post(f"/api/tickets/{ticket_id}/retry", json={"note": note})

    assert response.status_code == 200
    ticket = await _load(session_factory, ticket_id)
    assert (ticket.state, ticket.queued_for) == (State.QUEUED, Stage.IMPLEMENT)
    # The note is the reason of the owner's move into Queued (interface A).
    latest = await _last_transition(session_factory, ticket_id)
    assert (latest.to_state, latest.actor, latest.reason) == (State.QUEUED, Actor.OWNER, note)


async def test_a_ticket_that_failed_re_verifying_is_retried_there_and_loses_its_badge(
    owner: AsyncClient, session_factory: Sessions
) -> None:
    """7.4 and 7.9: a system fault while re-verifying is badged for the owner, and the
    retry returns the ticket to Re-verifying, its approval standing."""
    to_re_verifying: list[Step] = [
        *TO_PREVIEW_READY,
        (State.QUEUED, Actor.OWNER, Stage.RE_VERIFY),
        (State.RE_VERIFYING, SYS),
    ]
    ticket_id = await _ticket_in(session_factory, to_re_verifying)
    async with session_factory() as session, session.begin():
        ticket = await session.get_one(Ticket, ticket_id)
        await transition(session, ticket, State.FAILED, "Stuck", SYS, fault=True)

    [listed] = (await owner.get("/api/tickets")).json()
    assert (listed["state"], listed["system_fault"]) == ("failed", True)
    detail = (await owner.get(f"/api/tickets/{ticket_id}")).json()
    assert (detail["system_fault"], detail["actions"]) == (True, ["retry"])

    response = await owner.post(f"/api/tickets/{ticket_id}/retry", json={})

    assert response.status_code == 200
    ticket = await _load(session_factory, ticket_id)
    assert (ticket.state, ticket.queued_for, ticket.system_fault) == (
        State.QUEUED,
        Stage.RE_VERIFY,
        False,
    )
    assert (await owner.get(f"/api/tickets/{ticket_id}")).json()["system_fault"] is False


async def test_retrying_with_a_new_spend_limit_saves_it_with_the_move(
    owner: AsyncClient, session_factory: Sessions
) -> None:
    ticket_id = await _ticket_in(session_factory, TO_FAILED)
    await _spend(session_factory, ticket_id, "2.000000")

    response = await owner.post(f"/api/tickets/{ticket_id}/retry", json={"spend_limit_usd": "5.50"})

    assert response.status_code == 200
    ticket = await _load(session_factory, ticket_id)
    assert ticket.state is State.QUEUED
    assert ticket.spend_limit_usd == Decimal("5.50")


@pytest.mark.parametrize("limit", ["2.00", "1.00"])
async def test_a_new_spend_limit_must_be_above_the_spend_so_far(
    owner: AsyncClient, session_factory: Sessions, limit: str
) -> None:
    ticket_id = await _ticket_in(session_factory, TO_FAILED)
    await _spend(session_factory, ticket_id, "2.000000")

    response = await owner.post(f"/api/tickets/{ticket_id}/retry", json={"spend_limit_usd": limit})

    assert response.status_code == 422
    assert "US$2.00 already spent" in response.json()["detail"]
    ticket = await _load(session_factory, ticket_id)
    assert (ticket.state, ticket.spend_limit_usd) == (State.FAILED, Decimal(2))


async def test_only_a_failed_ticket_can_be_retried(
    owner: AsyncClient, session_factory: Sessions
) -> None:
    ticket_id = await _ticket_in(session_factory, TO_IMPLEMENTING)
    response = await owner.post(f"/api/tickets/{ticket_id}/retry", json={})
    assert response.status_code == 409
    assert response.json()["detail"] == "Can't retry a ticket that is implementing"


# --- Send back ---------------------------------------------------------------------------


async def test_the_owner_sends_a_blocked_ticket_back_with_a_note(
    owner: AsyncClient, session_factory: Sessions
) -> None:
    ticket_id = await _ticket_in(session_factory, TO_NEEDS_OWNER)

    note = "I removed the test that asserted the old behaviour"
    response = await owner.post(f"/api/tickets/{ticket_id}/send-back", json={"note": note})

    assert response.status_code == 200
    ticket = await _load(session_factory, ticket_id)
    assert (ticket.state, ticket.queued_for) == (State.QUEUED, Stage.IMPLEMENT)
    latest = await _last_transition(session_factory, ticket_id)
    assert (latest.actor, latest.reason) == (Actor.OWNER, note)


async def test_sending_back_needs_a_note(owner: AsyncClient, session_factory: Sessions) -> None:
    ticket_id = await _ticket_in(session_factory, TO_NEEDS_OWNER)
    assert (await owner.post(f"/api/tickets/{ticket_id}/send-back", json={})).status_code == 422
    assert (await _load(session_factory, ticket_id)).state is State.NEEDS_OWNER


async def test_only_a_blocked_ticket_can_be_sent_back(
    owner: AsyncClient, session_factory: Sessions
) -> None:
    ticket_id = await _ticket_in(session_factory, TO_FAILED)
    response = await owner.post(f"/api/tickets/{ticket_id}/send-back", json={"note": "Go"})
    assert response.status_code == 409


# --- Override triage ---------------------------------------------------------------------


@pytest.mark.parametrize("outcome", [State.DUPLICATE, State.OUT_OF_SCOPE, State.NEEDS_MORE_INFO])
async def test_the_owner_overrides_triage_with_a_reason(
    owner: AsyncClient, session_factory: Sessions, outcome: State
) -> None:
    ticket_id = await _ticket_in(session_factory, [(State.TRIAGING, SYS), (outcome, SYS)])

    reason = "This is a real bug: the date is lost on save"
    response = await owner.post(
        f"/api/tickets/{ticket_id}/override-triage", json={"reason": reason}
    )

    assert response.status_code == 200
    ticket = await _load(session_factory, ticket_id)
    assert (ticket.state, ticket.queued_for) == (State.QUEUED, Stage.SPECIFY)
    latest = await _last_transition(session_factory, ticket_id)
    assert (latest.actor, latest.reason) == (Actor.OWNER, reason)


async def test_triage_can_only_be_overridden_after_triage_turned_a_ticket_away(
    owner: AsyncClient, session_factory: Sessions
) -> None:
    ticket_id = await _ticket_in(session_factory, TO_QUEUED)
    response = await owner.post(f"/api/tickets/{ticket_id}/override-triage", json={"reason": "Go"})
    assert response.status_code == 409


# --- Resubmit ----------------------------------------------------------------------------

EDITED = {**BUG_REPORT, "steps_to_reproduce": "1. Sign in as rita@example.com\n2. Save a task"}


async def test_the_requester_resubmits_after_needs_more_info(
    client: AsyncClient, session_factory: Sessions
) -> None:
    rita = await _sign_in_as(client, "requester-1")
    ticket_id = await _ticket_in(session_factory, TO_NEEDS_MORE_INFO, requester_id=rita)

    response = await client.post(f"/api/tickets/{ticket_id}/resubmit", data=EDITED)

    assert response.status_code == 200
    assert response.json() == {"id": ticket_id, "state": "triaging"}
    ticket = await _load(session_factory, ticket_id)
    assert (ticket.state, ticket.resubmissions) == (State.TRIAGING, 1)
    # Redacted again before it is stored (ADR-0012).
    assert ticket.intake["steps_to_reproduce"] == "1. Sign in as <EMAIL_ADDRESS>\n2. Save a task"
    latest = await _last_transition(session_factory, ticket_id)
    assert latest.actor is Actor.REQUESTER


async def test_a_resubmission_is_checked_like_a_new_report(
    client: AsyncClient, session_factory: Sessions
) -> None:
    rita = await _sign_in_as(client, "requester-1")
    ticket_id = await _ticket_in(session_factory, TO_NEEDS_MORE_INFO, requester_id=rita)

    response = await client.post(
        f"/api/tickets/{ticket_id}/resubmit", data={**EDITED, "expected_result": ""}
    )

    assert response.status_code == 422
    assert [error["field"] for error in response.json()["errors"]] == ["expected_result"]
    ticket = await _load(session_factory, ticket_id)
    assert (ticket.state, ticket.intake) == (State.NEEDS_MORE_INFO, BUG_REPORT)


async def test_a_resubmission_cant_change_files(
    client: AsyncClient, session_factory: Sessions
) -> None:
    rita = await _sign_in_as(client, "requester-1")
    ticket_id = await _ticket_in(session_factory, TO_NEEDS_MORE_INFO, requester_id=rita)

    response = await client.post(
        f"/api/tickets/{ticket_id}/resubmit",
        data=EDITED,
        files={"screenshot": ("shot.png", b"\x89PNG\r\n\x1a\n", "image/png")},
    )

    assert response.status_code == 422
    assert response.json()["errors"][0]["field"] == "screenshot"
    assert (await _load(session_factory, ticket_id)).state is State.NEEDS_MORE_INFO


@pytest.mark.parametrize("who", ["requester-2", OWNER_ID])
async def test_only_the_person_who_filed_it_can_resubmit(
    client: AsyncClient, session_factory: Sessions, who: str
) -> None:
    rita = await _sign_in_as(client, "requester-1")
    ticket_id = await _ticket_in(session_factory, TO_NEEDS_MORE_INFO, requester_id=rita)
    await _sign_in_as(client, who)

    response = await client.post(f"/api/tickets/{ticket_id}/resubmit", data=EDITED)

    assert response.status_code == 403
    assert (await _load(session_factory, ticket_id)).state is State.NEEDS_MORE_INFO


async def test_only_a_ticket_needing_more_info_can_be_resubmitted(
    client: AsyncClient, session_factory: Sessions
) -> None:
    rita = await _sign_in_as(client, "requester-1")
    ticket_id = await _ticket_in(session_factory, TO_QUEUED, requester_id=rita)
    response = await client.post(f"/api/tickets/{ticket_id}/resubmit", data=EDITED)
    assert response.status_code == 409


async def test_resubmitting_stops_at_the_resubmission_limit(
    client: AsyncClient, session_factory: Sessions
) -> None:
    rita = await _sign_in_as(client, "requester-1")
    ticket_id = await _ticket_in(session_factory, TO_CLOSED, requester_id=rita)

    response = await client.post(f"/api/tickets/{ticket_id}/resubmit", data=EDITED)

    assert response.status_code == 409
    assert "resubmission limit" in response.json()["detail"]
    ticket = await _load(session_factory, ticket_id)
    assert (ticket.state, ticket.resubmissions, ticket.intake) == (
        State.NEEDS_MORE_INFO,
        2,
        BUG_REPORT,
    )


# --- What the ticket page offers ---------------------------------------------------------


async def test_the_ticket_page_offers_only_what_the_rules_allow_now(
    client: AsyncClient, session_factory: Sessions
) -> None:
    rita = await _sign_in_as(client, "requester-1")
    failed = await _ticket_in(session_factory, TO_FAILED, requester_id=rita)
    needs_info = await _ticket_in(session_factory, TO_NEEDS_MORE_INFO, requester_id=rita)
    closed = await _ticket_in(session_factory, TO_CLOSED, requester_id=rita)

    async def actions(ticket_id: int) -> list[str]:
        return (await client.get(f"/api/tickets/{ticket_id}")).json()["actions"]

    # The requester who filed them: resubmit, until the limit is reached.
    assert await actions(failed) == []
    assert await actions(needs_info) == ["resubmit"]
    assert await actions(closed) == []

    await _sign_in_as(client, "requester-2")
    assert await actions(needs_info) == []

    await _sign_in_as(client, OWNER_ID)
    assert await actions(failed) == ["retry"]  # Failed is final, so not cancellable
    assert await actions(needs_info) == ["cancel", "override_triage"]
    assert await actions(closed) == ["override_triage"]  # the owner can still override
