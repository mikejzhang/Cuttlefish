"""Previews through the API (spec 7.6, ARCHITECTURE.md 6, PLAN.md interface L): the
ticket page's view, recreating a stopped preview, the preview link, and the login check
Traefik asks for on every preview request."""

from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.config import Settings
from cuttlefish.db.models import Preview, PreviewStatus, PreviewStopReason, TimelineEvent
from cuttlefish.previews import preview_address
from cuttlefish.previews.routing import portal_url, public_url
from cuttlefish.previews.tokens import (
    AUTH_PATH,
    COOKIE_NAME,
    LOGIN_PATH,
    PassKind,
    PreviewPass,
    pass_key,
    sign_pass,
)
from tests.api.conftest import OWNER_ID, Clock, sign_in
from tests.api.tokens import NOW
from tests.lifecycle.helpers import TO_PREVIEW_READY, TO_QUEUED, Step, new_ticket, walk

NOW_AT = datetime.fromtimestamp(NOW, UTC)


async def _me(client: AsyncClient) -> int:
    response = await client.get("/api/me")
    assert response.status_code == 200
    return response.json()["id"]


async def ticket_in(
    sessions: async_sessionmaker[AsyncSession], steps: list[Step], requester_id: int | None = None
) -> int:
    async with sessions() as session, session.begin():
        ticket = await new_ticket(session)
        ticket.requester_id = requester_id
        return (await walk(session, ticket, steps)).id


async def add_preview(
    sessions: async_sessionmaker[AsyncSession],
    ticket_id: int,
    settings: Settings,
    status: PreviewStatus = PreviewStatus.RUNNING,
    **fields: object,
) -> int:
    values: dict[str, object] = {
        "ticket_id": ticket_id,
        "status": status,
        "address": preview_address(ticket_id, settings),
    }
    if status is not PreviewStatus.REQUESTED:
        values |= {"commit": "c" * 40, "container": f"c-{ticket_id}", "started_at": NOW_AT}
    if status is PreviewStatus.RUNNING:
        values |= {"ready_at": NOW_AT, "expires_at": NOW_AT + timedelta(hours=72)}
    if status is PreviewStatus.STOPPED:
        values |= {"stop_reason": PreviewStopReason.EXPIRED, "stopped_at": NOW_AT}
    values |= fields
    async with sessions() as session, session.begin():
        preview = Preview(**values)
        session.add(preview)
        await session.flush()
        return preview.id


# --- The ticket page's view -------------------------------------------------------------


async def test_a_ticket_without_a_preview(
    owner: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    ticket_id = await ticket_in(session_factory, TO_PREVIEW_READY)
    body = (await owner.get(f"/api/tickets/{ticket_id}/preview")).json()
    assert body["state"] == "none"
    assert body["open_url"] is None
    assert body["can_recreate"] is True  # the owner, and the ticket has a fix to show


async def test_everyone_signed_in_sees_a_running_preview(
    requester: AsyncClient, session_factory: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    ticket_id = await ticket_in(session_factory, TO_PREVIEW_READY)
    await add_preview(session_factory, ticket_id, settings)

    body = (await requester.get(f"/api/tickets/{ticket_id}/preview")).json()

    assert body["state"] == "running"
    assert body["open_url"] == f"/api/tickets/{ticket_id}/preview/open"
    assert body["address"] == public_url(preview_address(ticket_id, settings), settings)
    assert datetime.fromisoformat(body["expires_at"]) == NOW_AT + timedelta(hours=72)
    assert body["can_recreate"] is False  # not their ticket, and it's running anyway


async def test_why_a_preview_stopped_is_in_plain_words(
    requester: AsyncClient, session_factory: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    ticket_id = await ticket_in(session_factory, TO_PREVIEW_READY, await _me(requester))
    await add_preview(session_factory, ticket_id, settings, PreviewStatus.STOPPED)
    body = (await requester.get(f"/api/tickets/{ticket_id}/preview")).json()
    assert body["state"] == "stopped"
    assert body["stop_reason"] == "The preview expired. It can be started again from this page."
    assert body["can_recreate"] is True  # their own ticket


@pytest.mark.parametrize(("role", "sees_error"), [("owner", True), ("requester", False)])
async def test_why_it_failed_is_for_the_owner_only(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    role: str,
    sees_error: bool,
) -> None:
    sub = OWNER_ID if role == "owner" else "requester-1"
    assert (await sign_in(client, sub=sub)).status_code == 303
    ticket_id = await ticket_in(session_factory, TO_PREVIEW_READY)
    await add_preview(
        session_factory, ticket_id, settings, PreviewStatus.FAILED, error="pnpm build failed"
    )
    body = (await client.get(f"/api/tickets/{ticket_id}/preview")).json()
    assert body["state"] == "failed"
    assert (body["error"] == "pnpm build failed") is sees_error
    assert (body["error"] is None) is not sees_error


async def test_an_unknown_ticket_has_no_preview(owner: AsyncClient) -> None:
    assert (await owner.get("/api/tickets/999/preview")).status_code == 404


async def test_previews_need_a_portal_session(client: AsyncClient) -> None:
    assert (await client.get("/api/tickets/1/preview")).status_code == 401
    assert (await client.post("/api/tickets/1/preview")).status_code == 401
    assert (await client.get("/api/tickets/1/preview/open")).status_code == 401


# --- Recreating -------------------------------------------------------------------------


async def test_the_owner_asks_for_a_stopped_preview_again(
    owner: AsyncClient, session_factory: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    ticket_id = await ticket_in(session_factory, TO_PREVIEW_READY)
    await add_preview(session_factory, ticket_id, settings, PreviewStatus.STOPPED)

    response = await owner.post(f"/api/tickets/{ticket_id}/preview")

    assert response.status_code == 202
    assert response.json()["state"] == "requested"
    async with session_factory() as session:
        latest = await session.scalar(select(Preview).order_by(Preview.id.desc()))
        event = await session.scalar(
            select(TimelineEvent).where(TimelineEvent.kind == "preview_requested")
        )
    assert latest is not None
    assert latest.status is PreviewStatus.REQUESTED
    assert latest.requested_by_id == await _me(owner)
    assert event is not None
    assert event.message == "Olive Owner asked for the preview to be started again."

    again = await owner.post(f"/api/tickets/{ticket_id}/preview")
    assert again.status_code == 409


async def test_the_requester_may_ask_for_their_own_tickets_preview(
    requester: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    mine = await ticket_in(session_factory, TO_PREVIEW_READY, await _me(requester))
    someone_elses = await ticket_in(session_factory, TO_PREVIEW_READY)
    assert (await requester.post(f"/api/tickets/{mine}/preview")).status_code == 202
    assert (await requester.post(f"/api/tickets/{someone_elses}/preview")).status_code == 403


async def test_only_a_verified_fix_can_be_previewed(
    owner: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    ticket_id = await ticket_in(session_factory, TO_QUEUED)
    assert (await owner.post(f"/api/tickets/{ticket_id}/preview")).status_code == 409


async def test_a_running_preview_cant_be_asked_for_again(
    owner: AsyncClient, session_factory: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    ticket_id = await ticket_in(session_factory, TO_PREVIEW_READY)
    await add_preview(session_factory, ticket_id, settings)
    assert (await owner.post(f"/api/tickets/{ticket_id}/preview")).status_code == 409


# --- The preview link and the login check -----------------------------------------------


def key(settings: Settings) -> bytes:
    assert settings.session_secret is not None
    return pass_key(settings.session_secret.get_secret_value())


async def check(
    client: AsyncClient, host: str, uri: str = "/", cookie: str | None = None
) -> Response:
    """Ask the login check as Traefik does."""
    headers = {"X-Forwarded-Host": host, "X-Forwarded-Uri": uri, "X-Forwarded-Proto": "http"}
    if cookie is not None:
        headers["Cookie"] = f"{COOKIE_NAME}={cookie}"
    return await client.get("/api/previews/auth", headers=headers)


async def open_link(client: AsyncClient, ticket_id: int) -> tuple[str, str]:
    """Follow the preview link: returns the preview's host and the link pass."""
    response = await client.get(f"/api/tickets/{ticket_id}/preview/open")
    assert response.status_code == 303, response.text
    target = urlsplit(response.headers["location"])
    assert target.path == AUTH_PATH
    return target.netloc, parse_qs(target.query)["token"][0]


async def test_the_link_sends_a_signed_in_visitor_to_the_preview(
    requester: AsyncClient, session_factory: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    ticket_id = await ticket_in(session_factory, TO_PREVIEW_READY)
    await add_preview(session_factory, ticket_id, settings)

    netloc, token = await open_link(requester, ticket_id)
    host = netloc.split(":")[0]
    assert host == preview_address(ticket_id, settings)

    swapped = await check(requester, netloc, f"{AUTH_PATH}?token={token}")
    assert swapped.status_code == 302
    assert swapped.headers["location"] == f"http://{netloc}{LOGIN_PATH}"
    set_cookie = swapped.headers["set-cookie"]
    assert set_cookie.startswith(f"{COOKIE_NAME}=")
    assert "HttpOnly" in set_cookie
    assert "SameSite=lax" in set_cookie
    assert "Domain" not in set_cookie  # this preview's address only
    cookie = set_cookie.split(";")[0].split("=", 1)[1]

    passed = await check(requester, netloc, "/tasks?x=1", cookie)
    assert passed.status_code == 204


async def test_the_link_needs_a_running_preview_and_a_session(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    stopped = await ticket_in(session_factory, TO_PREVIEW_READY)
    await add_preview(session_factory, stopped, settings, PreviewStatus.STOPPED)
    assert (await client.get(f"/api/tickets/{stopped}/preview/open")).status_code == 401
    assert (await sign_in(client, sub="requester-1")).status_code == 303
    assert (await client.get(f"/api/tickets/{stopped}/preview/open")).status_code == 409


async def test_without_a_pass_the_visitor_is_sent_to_the_portal(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    ticket_id = await ticket_in(session_factory, TO_PREVIEW_READY)
    await add_preview(session_factory, ticket_id, settings)
    host = preview_address(ticket_id, settings)
    for response in (
        await check(client, host),
        await check(client, host, AUTH_PATH),
        await check(client, host, f"{AUTH_PATH}?token=not-a-token"),
        await check(client, host, "/", "not-a-cookie"),
    ):
        assert response.status_code == 302
        assert response.headers["location"] == f"{portal_url(settings)}/tickets/{ticket_id}"
        assert "set-cookie" not in response.headers


async def test_an_address_that_isnt_a_preview_is_refused(client: AsyncClient) -> None:
    for host in ("evil.example", "preview-1.other-database.localhost", ""):
        assert (await check(client, host)).status_code == 401


def grant(ticket_id: int, preview_id: int, settings: Settings, **changes: object) -> PreviewPass:
    values: dict[str, object] = {
        "ticket_id": ticket_id,
        "preview_id": preview_id,
        "host": preview_address(ticket_id, settings),
        "user_id": 1,
        "expires": NOW + 3600,
    }
    return PreviewPass(**(values | changes))  # pyright: ignore[reportArgumentType]


async def test_a_pass_works_only_for_its_own_preview(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    one = await ticket_in(session_factory, TO_PREVIEW_READY)
    two = await ticket_in(session_factory, TO_PREVIEW_READY)
    one_preview = await add_preview(session_factory, one, settings)
    await add_preview(session_factory, two, settings)
    cookie = sign_pass(grant(one, one_preview, settings), PassKind.COOKIE, key(settings), NOW)

    assert (await check(client, preview_address(one, settings), "/", cookie)).status_code == 204
    assert (await check(client, preview_address(two, settings), "/", cookie)).status_code == 302


async def test_one_kind_of_pass_cant_stand_in_for_the_other(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    ticket_id = await ticket_in(session_factory, TO_PREVIEW_READY)
    preview_id = await add_preview(session_factory, ticket_id, settings)
    host = preview_address(ticket_id, settings)
    link = sign_pass(grant(ticket_id, preview_id, settings), PassKind.LINK, key(settings), NOW)
    cookie = sign_pass(grant(ticket_id, preview_id, settings), PassKind.COOKIE, key(settings), NOW)
    assert (await check(client, host, "/", link)).status_code == 302
    assert (await check(client, host, f"{AUTH_PATH}?token={cookie}")).status_code == 302


async def test_a_pass_signed_with_another_key_is_refused(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    ticket_id = await ticket_in(session_factory, TO_PREVIEW_READY)
    preview_id = await add_preview(session_factory, ticket_id, settings)
    forged = sign_pass(
        grant(ticket_id, preview_id, settings), PassKind.COOKIE, pass_key("x" * 40), NOW
    )
    host = preview_address(ticket_id, settings)
    assert (await check(client, host, "/", forged)).status_code == 302


async def test_the_link_pass_lasts_a_minute(
    requester: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    clock: Clock,
) -> None:
    ticket_id = await ticket_in(session_factory, TO_PREVIEW_READY)
    await add_preview(session_factory, ticket_id, settings)
    netloc, token = await open_link(requester, ticket_id)
    clock.now += 60 + 31  # its minute, and the allowance for clock differences
    assert (await check(requester, netloc, f"{AUTH_PATH}?token={token}")).status_code == 302


@pytest.mark.parametrize("change", ["stopped", "expired", "recreated"])
async def test_the_cookie_stops_working_with_its_preview(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    clock: Clock,
    change: str,
) -> None:
    ticket_id = await ticket_in(session_factory, TO_PREVIEW_READY)
    preview_id = await add_preview(session_factory, ticket_id, settings)
    host = preview_address(ticket_id, settings)
    cookie = sign_pass(
        grant(ticket_id, preview_id, settings, expires=NOW + 10**6),
        PassKind.COOKIE,
        key(settings),
        NOW,
    )
    assert (await check(client, host, "/", cookie)).status_code == 204

    async with session_factory() as session, session.begin():
        preview = await session.get(Preview, preview_id)
        assert preview is not None
        if change == "expired":
            clock.now += 72 * 3600
        else:
            preview.status = PreviewStatus.STOPPED
            preview.stop_reason = PreviewStopReason.LIMIT
            preview.stopped_at = NOW_AT
    if change == "recreated":
        await add_preview(session_factory, ticket_id, settings)

    assert (await check(client, host, "/", cookie)).status_code == 302


async def test_the_cookie_lasts_no_longer_than_the_preview(
    requester: AsyncClient, session_factory: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    ticket_id = await ticket_in(session_factory, TO_PREVIEW_READY)
    await add_preview(
        session_factory, ticket_id, settings, expires_at=NOW_AT + timedelta(minutes=30)
    )
    netloc, token = await open_link(requester, ticket_id)
    swapped = await check(requester, netloc, f"{AUTH_PATH}?token={token}")
    assert "Max-Age=1800" in swapped.headers["set-cookie"]
