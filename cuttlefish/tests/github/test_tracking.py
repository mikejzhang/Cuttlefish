"""Following the pull request to *Merged* or *Not merged* (spec 7.7, ADR-0010): GitHub's
webhook, the periodic check for missed events, and the ticket page's endpoint.

The API runs in process over the test database, with the GitHub App talking to the
fake and its background task off, so each test drives the rounds itself.
"""

import hashlib
import hmac
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest_asyncio
from httpx import ASGITransport, AsyncClient, Response
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.api import create_app
from cuttlefish.api.redaction import Redactor
from cuttlefish.config import Settings
from cuttlefish.db.models import PullRequest, PullRequestStatus, TicketTransition
from cuttlefish.github.app import GitHubApp
from cuttlefish.github.pulls import open_pull_request
from cuttlefish.github.tracking import MERGED_REASON, check_open_pull_requests, not_merged_reason
from cuttlefish.lifecycle.settings import load_owner_settings
from cuttlefish.lifecycle.states import Actor, State
from tests.api.conftest import BASE_URL, OWNER_ID, Clock, sign_in
from tests.api.conftest import redactor as redactor
from tests.api.tokens import KEY, NOW
from tests.github.approved import Approved, approved_ticket, ticket_state
from tests.github.fakes import FakeGitHub

SECRET = "webhook-secret"  # noqa: S105  (as in the settings fixture)


@pytest_asyncio.fixture
async def client(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    redactor: Redactor,
    github_app: GitHubApp,
) -> AsyncIterator[AsyncClient]:
    api_settings = settings.model_copy(
        update={
            "identity_key": SecretStr(KEY),
            "session_secret": SecretStr("test-session-secret-at-least-32-bytes"),
            "owner_id": OWNER_ID,
        }
    )
    app = create_app(
        api_settings,
        sessions=session_factory,
        redactor=redactor,
        clock=Clock(NOW),
        github=github_app,
        github_tasks=False,
    )
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url=BASE_URL) as client,
    ):
        yield client


@pytest_asyncio.fixture
async def opened(
    session_factory: async_sessionmaker[AsyncSession],
    github_app: GitHubApp,
    remote: tuple[Path, str],
    tmp_path: Path,
) -> Approved:
    """An approved ticket whose pull request, #1, is open."""
    approved = await approved_ticket(session_factory, remote[0], tmp_path / "work")
    assert await open_pull_request(session_factory, github_app, approved.ticket_id)
    return approved


async def deliver(
    client: AsyncClient,
    payload: dict[str, Any],
    *,
    event: str = "pull_request",
    secret: str = SECRET,
) -> Response:
    body = json.dumps(payload).encode()
    signature = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    headers = {"X-GitHub-Event": event, "X-Hub-Signature-256": signature}
    return await client.post("/api/github/webhook", content=body, headers=headers)


async def moves(
    sessions: async_sessionmaker[AsyncSession], ticket_id: int
) -> list[TicketTransition]:
    async with sessions() as session:
        rows = await session.scalars(
            select(TicketTransition)
            .where(TicketTransition.ticket_id == ticket_id)
            .order_by(TicketTransition.id)
        )
        return list(rows)


async def pull_row(sessions: async_sessionmaker[AsyncSession]) -> PullRequest:
    async with sessions() as session:
        row = await session.scalar(select(PullRequest))
        assert row is not None
        return row


async def test_a_merged_pull_request_makes_the_ticket_merged(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    fake_github: FakeGitHub,
    opened: Approved,
) -> None:
    fake_github.merge(1)

    response = await deliver(client, fake_github.webhook(1))

    assert response.status_code == 204
    assert await ticket_state(session_factory, opened.ticket_id) is State.MERGED
    last = (await moves(session_factory, opened.ticket_id))[-1]
    assert (last.reason, last.actor) == (MERGED_REASON, Actor.SYSTEM)  # reported by GitHub
    assert (await pull_row(session_factory)).status is PullRequestStatus.MERGED


async def test_a_repeated_delivery_changes_nothing(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    fake_github: FakeGitHub,
    opened: Approved,
) -> None:
    fake_github.merge(1)
    for _ in range(3):
        assert (await deliver(client, fake_github.webhook(1))).status_code == 204

    merged = [
        m for m in await moves(session_factory, opened.ticket_id) if m.to_state is State.MERGED
    ]
    assert len(merged) == 1


async def test_closed_unmerged_is_not_merged_with_the_owners_last_comment(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    fake_github: FakeGitHub,
    opened: Approved,
) -> None:
    fake_github.comment(1, "the-owner", "Looks odd at first")
    fake_github.comment(1, "someone-else", "Not the owner")
    fake_github.comment(1, "ci-bot", "Checks passed", bot=True)
    fake_github.close(1, by="the-owner", comment="I fixed this by hand  in #12.")

    assert (await deliver(client, fake_github.webhook(1, by="the-owner"))).status_code == 204

    assert await ticket_state(session_factory, opened.ticket_id) is State.NOT_MERGED
    last = (await moves(session_factory, opened.ticket_id))[-1]
    assert last.reason == not_merged_reason("I fixed this by hand in #12.")
    row = await pull_row(session_factory)
    assert (row.status, row.closed_reason) == (
        PullRequestStatus.CLOSED,
        "I fixed this by hand in #12.",
    )


async def test_closed_without_a_comment_says_so(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    fake_github: FakeGitHub,
    opened: Approved,
) -> None:
    fake_github.close(1)

    await deliver(client, fake_github.webhook(1))

    last = (await moves(session_factory, opened.ticket_id))[-1]
    assert (last.to_state, last.reason) == (State.NOT_MERGED, not_merged_reason(None))


async def test_a_bad_or_missing_signature_is_refused(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    fake_github: FakeGitHub,
    opened: Approved,
) -> None:
    fake_github.merge(1)
    payload = fake_github.webhook(1)

    bad = await deliver(client, payload, secret="not-the-secret")  # noqa: S106
    missing = await client.post(
        "/api/github/webhook", json=payload, headers={"X-GitHub-Event": "pull_request"}
    )

    assert (bad.status_code, missing.status_code) == (401, 401)
    assert await ticket_state(session_factory, opened.ticket_id) is State.APPROVED


async def test_other_events_are_acknowledged_and_ignored(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    fake_github: FakeGitHub,
    opened: Approved,
) -> None:
    fake_github.merge(1)
    reopened = fake_github.webhook(1) | {"action": "reopened"}
    elsewhere = fake_github.webhook(1) | {"repository": {"full_name": "someone/else"}}

    responses = [
        await deliver(client, {"zen": "Keep it logically awesome."}, event="ping"),
        await deliver(client, reopened),
        await deliver(client, elsewhere),
        await deliver(client, {"ref": "main"}, event="push"),
    ]

    assert [r.status_code for r in responses] == [204, 204, 204, 204]
    assert await ticket_state(session_factory, opened.ticket_id) is State.APPROVED


async def test_the_periodic_check_catches_a_missed_webhook(
    session_factory: async_sessionmaker[AsyncSession],
    github_app: GitHubApp,
    fake_github: FakeGitHub,
    remote: tuple[Path, str],
    tmp_path: Path,
) -> None:
    merged = await approved_ticket(session_factory, remote[0], tmp_path / "a")
    closed = await approved_ticket(session_factory, remote[0], tmp_path / "b")
    waiting = await approved_ticket(session_factory, remote[0], tmp_path / "c")
    for approved in (merged, closed, waiting):
        await open_pull_request(session_factory, github_app, approved.ticket_id)
    fake_github.merge(1)
    fake_github.close(2, by="the-owner", comment="Not needed any more")
    async with session_factory() as session, session.begin():
        (await load_owner_settings(session)).paused = True  # tracking carries on (7.9)

    assert await check_open_pull_requests(session_factory, github_app) == 2
    assert await check_open_pull_requests(session_factory, github_app) == 0

    assert await ticket_state(session_factory, merged.ticket_id) is State.MERGED
    assert await ticket_state(session_factory, closed.ticket_id) is State.NOT_MERGED
    assert (await moves(session_factory, closed.ticket_id))[-1].reason == not_merged_reason(
        "Not needed any more"
    )
    assert await ticket_state(session_factory, waiting.ticket_id) is State.APPROVED


async def test_the_ticket_page_shows_the_pull_request_to_whoever_can_see_the_ticket(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    github_app: GitHubApp,
    remote: tuple[Path, str],
    tmp_path: Path,
) -> None:
    approved = await approved_ticket(session_factory, remote[0], tmp_path / "work")
    url = f"/api/tickets/{approved.ticket_id}/pull-request"
    assert (await client.get(url)).status_code == 401  # signed out

    await sign_in(client, sub="requester-1", name="Rita Requester")
    before = await client.get(url)
    assert (before.status_code, before.json()) == (200, None)  # not opened yet
    await open_pull_request(session_factory, github_app, approved.ticket_id)

    for sub in ("requester-1", "requester-2", OWNER_ID):
        await sign_in(client, sub=sub, name=sub)
        response = await client.get(url)
        assert response.status_code == 200
        body = response.json()
        assert (body["status"], body["number"], body["large"]) == ("open", 1, False)
        assert body["url"].endswith("/pull/1")
    assert (await client.get("/api/tickets/999/pull-request")).status_code == 404
