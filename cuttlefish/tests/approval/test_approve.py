"""Approving a verified change through the API (task 4.5, interfaces G, K and L): who
may approve, the mirror refreshed first, *Queued, to re-verify*, a pause, and the
owner approving over a flagged comment."""

from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from cuttlefish.config import Settings
from cuttlefish.db.models import ApprovalMode, RejectionStatus, TicketTransition, Visibility
from cuttlefish.github.app import GitHubError
from cuttlefish.lifecycle.queue import claim_next
from cuttlefish.lifecycle.states import Actor, Stage, State
from cuttlefish.tracing import record_step
from cuttlefish.worker.agent import CHANGE_SIZE_EVENT
from tests.api.conftest import OWNER_ID
from tests.approval.conftest import (
    TO_EXPIRED,
    Sessions,
    events,
    load,
    load_rejection,
    rejection_on,
    set_mode,
    set_owner,
    sign_in_as,
    ticket_in,
)
from tests.lifecycle.helpers import TO_QUEUED

S = State
MODES = list(ApprovalMode)
HEAD = "c0ffee" * 6 + "abcd"

# (mode, who) -> may approve from Preview ready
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


class Mirror:
    """A stand-in for `refresh_mirror()` that records the ticket's state when called."""

    def __init__(self, sessions: Sessions) -> None:
        self.sessions = sessions
        self.head: str | None = HEAD
        self.error: Exception | None = None
        self.states_seen: list[State] = []
        self.ticket_id = 0

    async def __call__(self, settings: Settings, **_: object) -> str | None:
        assert isinstance(settings, Settings)
        self.states_seen.append((await load(self.sessions, self.ticket_id)).state)
        if self.error is not None:
            raise self.error
        return self.head


@pytest.fixture
def mirror(monkeypatch: pytest.MonkeyPatch, session_factory: Sessions) -> Mirror:
    fake = Mirror(session_factory)
    monkeypatch.setattr("cuttlefish.api.routes.decisions.refresh_mirror", fake)
    return fake


async def approve(client: AsyncClient, ticket_id: int) -> int:
    return (await client.post(f"/api/tickets/{ticket_id}/approve")).status_code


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


# --- Who approves (interface K) -----------------------------------------------------------


@pytest.mark.parametrize(("mode", "who"), sorted(ALLOWED), ids=str)
async def test_the_approval_mode_says_who_may_approve(
    client: AsyncClient, session_factory: Sessions, mirror: Mirror, mode: ApprovalMode, who: str
) -> None:
    await set_mode(session_factory, mode)
    rita = await sign_in_as(client, "rita")
    ticket_id = mirror.ticket_id = await ticket_in(session_factory, requester_id=rita)
    await sign_in_as(client, SUBS[who])
    assert (await decision(client, ticket_id))["can_approve"] is ALLOWED[mode, who]

    status = await approve(client, ticket_id)

    ticket = await load(session_factory, ticket_id)
    if not ALLOWED[mode, who]:
        assert status == 403
        assert ticket.state is S.PREVIEW_READY
        assert mirror.states_seen == []  # refused before GitHub is called
        return
    assert status == 200
    assert (ticket.state, ticket.queued_for) == (S.QUEUED, Stage.RE_VERIFY)
    move = await last_move(session_factory, ticket_id)
    assert move.actor is (Actor.OWNER if who == "owner" else Actor.REQUESTER)
    assert move.reason.startswith("Approved by")


@pytest.mark.parametrize("mode", MODES, ids=str)
async def test_only_the_owner_approves_after_expiry(
    client: AsyncClient, session_factory: Sessions, mirror: Mirror, mode: ApprovalMode
) -> None:
    await set_mode(session_factory, mode)
    rita = await sign_in_as(client, "rita")
    ticket_id = mirror.ticket_id = await ticket_in(session_factory, TO_EXPIRED, requester_id=rita)

    assert await approve(client, ticket_id) == 403
    await sign_in_as(client, OWNER_ID)
    assert await approve(client, ticket_id) == 200

    ticket = await load(session_factory, ticket_id)
    assert (ticket.state, ticket.queued_for) == (S.QUEUED, Stage.RE_VERIFY)
    assert (await last_move(session_factory, ticket_id)).from_state is S.EXPIRED_NO_RESPONSE


async def test_a_ticket_not_awaiting_a_decision_cant_be_approved(
    client: AsyncClient, session_factory: Sessions, mirror: Mirror
) -> None:
    rita = await sign_in_as(client, "rita")
    ticket_id = mirror.ticket_id = await ticket_in(session_factory, TO_QUEUED, requester_id=rita)
    assert await approve(client, ticket_id) == 409


async def test_nobody_approves_while_a_comment_is_being_read(
    client: AsyncClient, session_factory: Sessions, mirror: Mirror
) -> None:
    await set_mode(session_factory, ApprovalMode.EITHER)
    rita = await sign_in_as(client, "rita")
    ticket_id = mirror.ticket_id = await ticket_in(session_factory, requester_id=rita)
    await rejection_on(session_factory, ticket_id, "Still broken", author_id=rita)

    assert (await decision(client, ticket_id))["can_approve"] is False
    assert await approve(client, ticket_id) == 409
    await sign_in_as(client, OWNER_ID)
    assert await approve(client, ticket_id) == 409
    assert (await load(session_factory, ticket_id)).state is S.PREVIEW_READY


async def test_the_owner_approves_over_a_flagged_comment_which_settles_it(
    client: AsyncClient, session_factory: Sessions, mirror: Mirror
) -> None:
    rita = await sign_in_as(client, "rita")
    ticket_id = mirror.ticket_id = await ticket_in(session_factory, requester_id=rita)
    rejection_id = await rejection_on(
        session_factory, ticket_id, "Add dark mode", author_id=rita, status=RejectionStatus.FLAGGED
    )

    assert await approve(client, ticket_id) == 403  # the requester waits for the owner
    await sign_in_as(client, OWNER_ID)
    assert (await decision(client, ticket_id))["can_approve"] is True
    assert await approve(client, ticket_id) == 200

    rejection = await load_rejection(session_factory, rejection_id)
    assert rejection.status is RejectionStatus.DISMISSED
    assert rejection.settled_at is not None
    ticket = await load(session_factory, ticket_id)
    assert (ticket.state, ticket.queued_for, ticket.rejections) == (S.QUEUED, Stage.RE_VERIFY, 0)
    [told] = await events(session_factory, ticket_id, "rejection_dismissed")
    assert told.visibility is Visibility.REQUESTER
    assert "approved the change" in told.message


# --- The mirror (interface G) -------------------------------------------------------------


async def test_the_mirror_is_refreshed_before_the_ticket_is_queued(
    client: AsyncClient, session_factory: Sessions, mirror: Mirror
) -> None:
    rita = await sign_in_as(client, "rita")
    ticket_id = mirror.ticket_id = await ticket_in(session_factory, requester_id=rita)

    assert await approve(client, ticket_id) == 200

    assert mirror.states_seen == [S.PREVIEW_READY]
    [refreshed] = await events(session_factory, ticket_id, "mirror_refreshed")
    assert refreshed.visibility is Visibility.OWNER
    assert refreshed.data == {"commit": HEAD}


async def test_without_github_the_approval_still_queues_the_ticket(
    client: AsyncClient, session_factory: Sessions, mirror: Mirror
) -> None:
    mirror.head = None  # what `refresh_mirror()` returns without a configured App
    rita = await sign_in_as(client, "rita")
    ticket_id = mirror.ticket_id = await ticket_in(session_factory, requester_id=rita)

    assert await approve(client, ticket_id) == 200

    assert (await load(session_factory, ticket_id)).state is S.QUEUED
    assert await events(session_factory, ticket_id, "mirror_refreshed") == []


async def test_when_github_cant_be_reached_nothing_moves(
    client: AsyncClient, session_factory: Sessions, mirror: Mirror
) -> None:
    mirror.error = GitHubError("GET /repos/owner/app failed: ConnectError")
    rita = await sign_in_as(client, "rita")
    ticket_id = mirror.ticket_id = await ticket_in(session_factory, requester_id=rita)

    response = await client.post(f"/api/tickets/{ticket_id}/approve")

    assert response.status_code == 502
    assert "Try again" in response.json()["detail"]
    assert (await load(session_factory, ticket_id)).state is S.PREVIEW_READY
    assert (await decision(client, ticket_id))["can_approve"] is True  # they can retry


async def test_the_real_mirror_is_skipped_without_a_configured_app(
    client: AsyncClient, session_factory: Sessions
) -> None:
    """The API's tests configure no GitHub App, so the real `refresh_mirror()` is a no-op."""
    rita = await sign_in_as(client, "rita")
    ticket_id = await ticket_in(session_factory, requester_id=rita)
    assert await approve(client, ticket_id) == 200
    assert (await load(session_factory, ticket_id)).queued_for is Stage.RE_VERIFY


# --- A pause (7.9) ------------------------------------------------------------------------


async def test_an_approval_during_a_pause_waits_in_the_queue(
    client: AsyncClient, session_factory: Sessions, mirror: Mirror
) -> None:
    await set_owner(session_factory, paused=True)
    rita = await sign_in_as(client, "rita")
    ticket_id = mirror.ticket_id = await ticket_in(session_factory, requester_id=rita)

    assert await approve(client, ticket_id) == 200

    async with session_factory() as session, session.begin():
        assert await claim_next(session) is None  # the agent doesn't pick it up
    ticket = await load(session_factory, ticket_id)
    assert (ticket.state, ticket.queued_for) == (S.QUEUED, Stage.RE_VERIFY)

    await set_owner(session_factory, paused=False)
    async with session_factory() as session, session.begin():
        claimed = await claim_next(session)
        assert claimed is not None
        assert (claimed.id, claimed.state) == (ticket_id, S.RE_VERIFYING)


# --- The change's size on the decision (interface L) --------------------------------------


async def record_size(sessions: Sessions, ticket_id: int, *, large: bool) -> None:
    """A `change_size` event, as the worker records it at *Preview ready*."""
    data = {
        "commit": HEAD,
        "files_changed": 7 if large else 1,
        "lines_changed": 300 if large else 2,
        "large": large,
        "large_change_files": 5,
        "large_change_lines": 150,
    }
    async with sessions() as session, session.begin():
        with record_step(session, ticket_id, CHANGE_SIZE_EVENT, "Size", Visibility.OWNER, data):
            pass


async def test_the_owner_sees_the_latest_change_size_and_the_requester_doesnt(
    client: AsyncClient, session_factory: Sessions
) -> None:
    rita = await sign_in_as(client, "rita")
    ticket_id = await ticket_in(session_factory, requester_id=rita)
    await record_size(session_factory, ticket_id, large=False)
    await record_size(session_factory, ticket_id, large=True)  # a later revision

    assert (await decision(client, ticket_id))["change_size"] is None
    await sign_in_as(client, OWNER_ID)
    assert (await decision(client, ticket_id))["change_size"] == {
        "files": 7,
        "lines": 300,
        "large": True,
        "large_change_files": 5,
        "large_change_lines": 150,
    }


async def test_no_size_is_shown_once_the_decision_is_made(
    client: AsyncClient, session_factory: Sessions, mirror: Mirror
) -> None:
    await sign_in_as(client, OWNER_ID)
    await set_mode(session_factory, ApprovalMode.OWNER_ALONE)
    ticket_id = mirror.ticket_id = await ticket_in(session_factory)
    await record_size(session_factory, ticket_id, large=True)

    assert await approve(client, ticket_id) == 200

    seen = await decision(client, ticket_id)
    assert (seen["change_size"], seen["can_approve"], seen["who_decides"]) == (None, False, None)
