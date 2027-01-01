"""Rejecting, settling flagged comments and switching routes through the API (task 4.4,
interfaces K and L)."""

from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from cuttlefish.db.models import (
    ApprovalMode,
    RejectionStatus,
    Ticket,
    TicketTransition,
    Visibility,
)
from cuttlefish.lifecycle.states import Actor, Stage, State
from cuttlefish.lifecycle.transitions import transition
from cuttlefish.worker.decisions import decision_step
from tests.api.conftest import OWNER_ID
from tests.approval.conftest import (
    TO_EXPIRED,
    Sessions,
    classified,
    events,
    load,
    load_rejection,
    rejection_on,
    set_mode,
    set_owner,
    sign_in_as,
    ticket_in,
)
from tests.lifecycle.helpers import TO_QUEUED, Step
from tests.worker.conftest import MakeDeps

S = State
COMMENT = "Still broken: the date disappears when I save."
MODES = list(ApprovalMode)


async def reject(client: AsyncClient, ticket_id: int, comment: str = COMMENT) -> int:
    response = await client.post(f"/api/tickets/{ticket_id}/reject", json={"comment": comment})
    return response.status_code


async def decision(client: AsyncClient, ticket_id: int) -> dict[str, Any]:
    response = await client.get(f"/api/tickets/{ticket_id}/decision")
    assert response.status_code == 200
    return response.json()


async def last_move(sessions: Sessions, ticket_id: int) -> TicketTransition:
    async with sessions() as session:
        move = await session.scalar(
            select(TicketTransition)
            .where(TicketTransition.ticket_id == ticket_id)
            .order_by(TicketTransition.id.desc())
            .limit(1)
        )
        assert move is not None
        return move


# --- Who decides (interface K) ------------------------------------------------------------

# (mode, who) -> may reject from Preview ready
ALLOWED = {
    (ApprovalMode.REQUESTER_CONFIRMS, "requester"): True,
    (ApprovalMode.REQUESTER_CONFIRMS, "owner"): False,
    (ApprovalMode.REQUESTER_CONFIRMS, "stranger"): False,
    (ApprovalMode.OWNER_ALONE, "requester"): False,
    (ApprovalMode.OWNER_ALONE, "owner"): True,
    (ApprovalMode.OWNER_ALONE, "stranger"): False,
    (ApprovalMode.EITHER, "requester"): True,
    (ApprovalMode.EITHER, "owner"): True,
    (ApprovalMode.EITHER, "stranger"): False,
}
SUBS = {"requester": "rita", "owner": OWNER_ID, "stranger": "sam"}


@pytest.mark.parametrize(("mode", "who"), sorted(ALLOWED), ids=str)
async def test_the_approval_mode_says_who_may_reject(
    client: AsyncClient, session_factory: Sessions, mode: ApprovalMode, who: str
) -> None:
    await set_mode(session_factory, mode)
    rita = await sign_in_as(client, "rita")
    ticket_id = await ticket_in(session_factory, requester_id=rita)
    await sign_in_as(client, SUBS[who])

    status = await reject(client, ticket_id)

    assert status == (201 if ALLOWED[mode, who] else 403)
    assert (await decision(client, ticket_id))["can_reject"] is False  # one open, or not theirs


@pytest.mark.parametrize("mode", MODES, ids=str)
async def test_only_the_owner_rejects_after_expiry(
    client: AsyncClient, session_factory: Sessions, mode: ApprovalMode
) -> None:
    await set_mode(session_factory, mode)
    rita = await sign_in_as(client, "rita")
    ticket_id = await ticket_in(session_factory, TO_EXPIRED, requester_id=rita)

    assert await reject(client, ticket_id) == 403
    await sign_in_as(client, OWNER_ID)
    assert await reject(client, ticket_id) == 201


async def test_a_rejection_is_recorded_waiting_redacted_and_on_the_timeline(
    client: AsyncClient, session_factory: Sessions
) -> None:
    rita = await sign_in_as(client, "rita")
    ticket_id = await ticket_in(session_factory, requester_id=rita)

    response = await client.post(
        f"/api/tickets/{ticket_id}/reject",
        json={"comment": "  Still broken. Call me on 212-555-0199 if you need to.  "},
    )

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "waiting"
    assert body["author"] == "requester"
    assert "212-555-0199" not in body["comment"]
    assert body["comment"].startswith("Still broken.")
    rejection = await load_rejection(session_factory, body["id"])
    assert (rejection.author_id, rejection.actor, rejection.from_state) == (
        rita,
        Actor.REQUESTER,
        S.PREVIEW_READY,
    )
    assert "212-555-0199" not in rejection.comment
    assert (await load(session_factory, ticket_id)).state is S.PREVIEW_READY  # not moved yet
    [received] = await events(session_factory, ticket_id, "rejection_received")
    assert received.visibility is Visibility.REQUESTER


@pytest.mark.parametrize("comment", ["", "   ", "x" * 2001])
async def test_a_rejection_needs_a_comment(
    client: AsyncClient, session_factory: Sessions, comment: str
) -> None:
    rita = await sign_in_as(client, "rita")
    ticket_id = await ticket_in(session_factory, requester_id=rita)
    assert await reject(client, ticket_id, comment) == 422


@pytest.mark.parametrize(
    "steps",
    [TO_QUEUED, [*TO_EXPIRED[:-2], (S.CANCELLED, Actor.OWNER)]],
    ids=["queued", "cancelled"],
)
async def test_a_ticket_not_awaiting_a_decision_cant_be_rejected(
    client: AsyncClient, session_factory: Sessions, steps: list[Step]
) -> None:
    rita = await sign_in_as(client, "rita")
    ticket_id = await ticket_in(session_factory, steps, requester_id=rita)
    assert await reject(client, ticket_id) == 409


async def test_nobody_rejects_while_a_comment_waits(
    client: AsyncClient, session_factory: Sessions
) -> None:
    await set_mode(session_factory, ApprovalMode.EITHER)
    rita = await sign_in_as(client, "rita")
    ticket_id = await ticket_in(session_factory, requester_id=rita)
    assert await reject(client, ticket_id) == 201

    assert await reject(client, ticket_id, "And another thing") == 409
    await sign_in_as(client, OWNER_ID)
    assert await reject(client, ticket_id, "Me too") == 409


async def test_while_a_comment_is_flagged_only_the_owner_decides(
    client: AsyncClient, session_factory: Sessions
) -> None:
    rita = await sign_in_as(client, "rita")
    ticket_id = await ticket_in(session_factory, requester_id=rita)
    await rejection_on(
        session_factory, ticket_id, "Add dark mode", author_id=rita, status=RejectionStatus.FLAGGED
    )

    assert await reject(client, ticket_id) == 403  # the requester, in the default mode
    seen = await decision(client, ticket_id)
    assert (seen["can_reject"], seen["can_resolve"]) == (False, False)
    assert "owner is reviewing" in str(seen["who_decides"])

    await sign_in_as(client, OWNER_ID)
    assert (await decision(client, ticket_id))["can_resolve"] is True
    assert await reject(client, ticket_id) == 409  # the owner settles the open one instead


async def test_an_unknown_ticket_is_404(client: AsyncClient) -> None:
    await sign_in_as(client, "rita")
    assert await reject(client, 999) == 404
    assert (await client.get("/api/tickets/999/decision")).status_code == 404


async def test_signed_out_is_401(client: AsyncClient, session_factory: Sessions) -> None:
    ticket_id = await ticket_in(session_factory)
    assert await reject(client, ticket_id) == 401


# --- The owner settles a flagged comment ----------------------------------------------------


async def flagged_ticket(client: AsyncClient, sessions: Sessions) -> tuple[int, int, int]:
    """A ticket whose requester's comment is flagged; `client` signed in as the owner."""
    rita = await sign_in_as(client, "rita")
    ticket_id = await ticket_in(sessions, requester_id=rita)
    rejection_id = await rejection_on(
        sessions, ticket_id, "Hmm, not sure", author_id=rita, status=RejectionStatus.FLAGGED
    )
    await sign_in_as(client, OWNER_ID)
    return ticket_id, rejection_id, rita


@pytest.mark.parametrize(
    ("route", "stage"), [("implement", Stage.IMPLEMENT), ("specify", Stage.SPECIFY)]
)
async def test_the_owner_resolves_a_flagged_comment_into_a_route(
    client: AsyncClient, session_factory: Sessions, route: str, stage: Stage
) -> None:
    ticket_id, rejection_id, _ = await flagged_ticket(client, session_factory)

    response = await client.post(
        f"/api/tickets/{ticket_id}/rejections/{rejection_id}/resolve",
        json={"route": route, "note": "Look at the save handler."},
    )

    assert response.status_code == 200
    ticket = await load(session_factory, ticket_id)
    assert (ticket.state, ticket.queued_for, ticket.rejections) == (S.QUEUED, stage, 1)
    move = await last_move(session_factory, ticket_id)
    assert (move.actor, move.reason) == (Actor.OWNER, "Hmm, not sure")
    rejection = await load_rejection(session_factory, rejection_id)
    assert (rejection.status, rejection.route, rejection.owner_note) == (
        RejectionStatus.SENT_BACK,
        stage,
        "Look at the save handler.",
    )
    [resolved] = await events(session_factory, ticket_id, "rejection_resolved")
    assert resolved.visibility is Visibility.REQUESTER


async def test_resolving_at_the_limit_ends_in_rejected_final(
    client: AsyncClient, session_factory: Sessions
) -> None:
    await set_owner(session_factory, rejection_limit=1)
    ticket_id, rejection_id, _ = await flagged_ticket(client, session_factory)

    response = await client.post(
        f"/api/tickets/{ticket_id}/rejections/{rejection_id}/resolve", json={"route": "implement"}
    )

    assert response.status_code == 200
    assert (await load(session_factory, ticket_id)).state is S.REJECTED_FINAL
    assert (await load_rejection(session_factory, rejection_id)).status is RejectionStatus.FINAL


async def test_dismissing_tells_the_requester_why_and_lets_them_decide_again(
    client: AsyncClient, session_factory: Sessions
) -> None:
    ticket_id, rejection_id, _ = await flagged_ticket(client, session_factory)
    message = "Dark mode is a new request; please file it separately."

    response = await client.post(
        f"/api/tickets/{ticket_id}/rejections/{rejection_id}/resolve",
        json={"route": "dismiss", "message": message},
    )

    assert response.status_code == 200
    ticket = await load(session_factory, ticket_id)
    assert (ticket.state, ticket.rejections) == (S.PREVIEW_READY, 0)
    rejection = await load_rejection(session_factory, rejection_id)
    assert (rejection.status, rejection.owner_note) == (RejectionStatus.DISMISSED, message)
    [dismissed] = await events(session_factory, ticket_id, "rejection_dismissed")
    assert dismissed.visibility is Visibility.REQUESTER
    assert message in dismissed.message

    await sign_in_as(client, "rita")
    seen = await decision(client, ticket_id)
    assert seen["can_reject"] is True
    [shown] = seen["rejections"]
    assert shown["owner_note"] == message
    assert await reject(client, ticket_id, "Still broken.") == 201


@pytest.mark.parametrize(
    "body",
    [
        {"route": "dismiss"},
        {"route": "dismiss", "message": "  "},
        {"route": "dismiss", "message": "No", "note": "For the agent"},
        {"route": "implement", "message": "For the requester"},
        {"route": "approve"},
    ],
)
async def test_a_resolution_must_fit_its_route(
    client: AsyncClient, session_factory: Sessions, body: dict[str, str]
) -> None:
    ticket_id, rejection_id, _ = await flagged_ticket(client, session_factory)
    response = await client.post(
        f"/api/tickets/{ticket_id}/rejections/{rejection_id}/resolve", json=body
    )
    assert response.status_code == 422
    assert (await load_rejection(session_factory, rejection_id)).status is RejectionStatus.FLAGGED


async def test_only_the_owner_resolves(client: AsyncClient, session_factory: Sessions) -> None:
    ticket_id, rejection_id, _ = await flagged_ticket(client, session_factory)
    await sign_in_as(client, "rita")
    response = await client.post(
        f"/api/tickets/{ticket_id}/rejections/{rejection_id}/resolve", json={"route": "implement"}
    )
    assert response.status_code == 403


async def test_only_a_flagged_comment_can_be_resolved(
    client: AsyncClient, session_factory: Sessions
) -> None:
    rita = await sign_in_as(client, "rita")
    ticket_id = await ticket_in(session_factory, requester_id=rita)
    waiting = await rejection_on(session_factory, ticket_id, COMMENT, author_id=rita)
    await sign_in_as(client, OWNER_ID)

    path = f"/api/tickets/{ticket_id}/rejections"
    assert (
        await client.post(f"{path}/{waiting}/resolve", json={"route": "implement"})
    ).status_code == 409
    assert (
        await client.post(f"{path}/999/resolve", json={"route": "implement"})
    ).status_code == 404


# --- The owner switches a queued rejection's route -----------------------------------------


async def sent_back(
    client: AsyncClient, sessions: Sessions, make_deps: MakeDeps, route: str = "fix_is_wrong"
) -> tuple[int, int]:
    """A ticket queued by a classified rejection; `client` signed in as the owner."""
    rita = await sign_in_as(client, "rita")
    ticket_id = await ticket_in(sessions, requester_id=rita)
    rejection_id = await rejection_on(sessions, ticket_id, COMMENT, author_id=rita)
    deps, _ = make_deps({"classify": [classified(route)]})
    assert await decision_step(deps)
    await sign_in_as(client, OWNER_ID)
    return ticket_id, rejection_id


async def test_the_owner_switches_a_queued_rejection_to_the_other_stage(
    client: AsyncClient, session_factory: Sessions, make_deps: MakeDeps
) -> None:
    ticket_id, rejection_id = await sent_back(client, session_factory, make_deps)
    assert (await decision(client, ticket_id))["can_reroute"] is True

    response = await client.post(
        f"/api/tickets/{ticket_id}/reroute",
        json={"stage": "specify", "note": "The test checks the wrong field."},
    )

    assert response.status_code == 200
    ticket = await load(session_factory, ticket_id)
    assert (ticket.state, ticket.queued_for, ticket.rejections) == (S.QUEUED, Stage.SPECIFY, 1)
    move = await last_move(session_factory, ticket_id)
    assert (move.from_state, move.actor, move.reason) == (
        S.QUEUED,
        Actor.OWNER,
        "The test checks the wrong field.",
    )
    assert (await load_rejection(session_factory, rejection_id)).route is Stage.SPECIFY

    # And back again, still before the run starts.
    response = await client.post(
        f"/api/tickets/{ticket_id}/reroute", json={"stage": "implement", "note": "No, the code."}
    )
    assert response.status_code == 200
    assert (await load(session_factory, ticket_id)).queued_for is Stage.IMPLEMENT


async def test_switching_is_refused_once_the_run_has_started(
    client: AsyncClient, session_factory: Sessions, make_deps: MakeDeps
) -> None:
    ticket_id, _ = await sent_back(client, session_factory, make_deps)
    async with session_factory() as session, session.begin():  # the agent claims it
        ticket = await session.get_one(Ticket, ticket_id)
        await transition(session, ticket, S.IMPLEMENTING, "Taken from the queue", Actor.SYSTEM)

    response = await client.post(
        f"/api/tickets/{ticket_id}/reroute", json={"stage": "specify", "note": "Too late?"}
    )

    assert response.status_code == 409
    assert (await decision(client, ticket_id))["can_reroute"] is False


@pytest.mark.parametrize(
    "body",
    [{"stage": "implement", "note": "Same stage"}, {"stage": "re_verify", "note": "x"}],
)
async def test_switching_needs_the_other_stage(
    client: AsyncClient, session_factory: Sessions, make_deps: MakeDeps, body: dict[str, str]
) -> None:
    ticket_id, _ = await sent_back(client, session_factory, make_deps)
    response = await client.post(f"/api/tickets/{ticket_id}/reroute", json=body)
    assert response.status_code in (409, 422)
    assert (await load(session_factory, ticket_id)).queued_for is Stage.IMPLEMENT


async def test_a_ticket_queued_for_another_reason_cant_be_switched(
    client: AsyncClient, session_factory: Sessions
) -> None:
    ticket_id = await ticket_in(session_factory, TO_QUEUED, frozen=False)  # after triage
    await sign_in_as(client, OWNER_ID)
    response = await client.post(
        f"/api/tickets/{ticket_id}/reroute", json={"stage": "implement", "note": "Skip specify"}
    )
    assert response.status_code == 409


async def test_only_the_owner_switches(
    client: AsyncClient, session_factory: Sessions, make_deps: MakeDeps
) -> None:
    ticket_id, _ = await sent_back(client, session_factory, make_deps)
    await sign_in_as(client, "rita")
    response = await client.post(
        f"/api/tickets/{ticket_id}/reroute", json={"stage": "specify", "note": "Please"}
    )
    assert response.status_code == 403


# --- What the ticket page shows (interface L) ----------------------------------------------


async def test_the_decision_shows_the_mode_the_limit_and_the_comments(
    client: AsyncClient, session_factory: Sessions, make_deps: MakeDeps
) -> None:
    ticket_id, _ = await sent_back(client, session_factory, make_deps)

    seen = await decision(client, ticket_id)

    assert seen["state"] == "queued"
    assert seen["approval_mode"] == "requester_confirms"
    assert seen["who_decides"] is None  # no decision due while queued
    assert (seen["rejections_used"], seen["rejection_limit"]) == (1, 2)
    [shown] = seen["rejections"]
    assert shown["comment"] == COMMENT
    assert shown["classification"] == "fix_is_wrong"
    assert shown["route"] == "implement"


@pytest.mark.parametrize(
    ("mode", "words"),
    [
        (ApprovalMode.REQUESTER_CONFIRMS, "reported the bug decides"),
        (ApprovalMode.OWNER_ALONE, "The owner decides"),
        (ApprovalMode.EITHER, "whoever acts first"),
    ],
)
async def test_the_decision_says_who_decides(
    client: AsyncClient, session_factory: Sessions, mode: ApprovalMode, words: str
) -> None:
    await set_mode(session_factory, mode)
    ticket_id = await ticket_in(session_factory)
    await sign_in_as(client, "sam")
    assert words in str((await decision(client, ticket_id))["who_decides"])


async def test_the_owners_note_for_the_agent_isnt_shown_to_the_requester(
    client: AsyncClient, session_factory: Sessions
) -> None:
    ticket_id, rejection_id, _ = await flagged_ticket(client, session_factory)
    await client.post(
        f"/api/tickets/{ticket_id}/rejections/{rejection_id}/resolve",
        json={"route": "implement", "note": "Check the save handler."},
    )
    [for_owner] = (await decision(client, ticket_id))["rejections"]
    assert for_owner["owner_note"] == "Check the save handler."

    await sign_in_as(client, "rita")
    [for_rita] = (await decision(client, ticket_id))["rejections"]
    assert for_rita["owner_note"] is None
