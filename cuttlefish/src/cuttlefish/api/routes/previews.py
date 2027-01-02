"""Previews on the ticket page, and the login check in front of every preview (spec 7.6,
ARCHITECTURE.md 6, PLAN.md interface L).

- `GET /api/tickets/{id}/preview`: the ticket's latest preview, for everyone signed in,
  as the ticket page is. Owner-only detail (why it failed) is left out for others.
- `POST /api/tickets/{id}/preview`: ask for a stopped preview to be started again, by
  the ticket's requester or the owner. Only the worker has Docker, so this records the
  request and the worker's preview loop starts it.
- `GET /api/tickets/{id}/preview/open`: the preview link. Given a portal session, it
  redirects to the preview with a one-minute link pass (`cuttlefish.previews.tokens`).
- `GET /api/previews/auth`: Traefik's forward auth, asked about every preview request.
  It swaps a link pass for the preview's own cookie, lets a request with a valid cookie
  through, and sends anyone else to the portal.
"""

from datetime import datetime
from typing import Literal
from urllib.parse import parse_qs, urlsplit

from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import PlainTextResponse, RedirectResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from cuttlefish.api.deps import CurrentUser, DbSession, ServicesDep
from cuttlefish.api.services import Services
from cuttlefish.db.models import (
    ACTIVE_PREVIEW_STATUSES,
    Preview,
    PreviewStatus,
    Ticket,
    User,
    UserRole,
    Visibility,
)
from cuttlefish.lifecycle.states import State
from cuttlefish.previews import words
from cuttlefish.previews.names import preview_address
from cuttlefish.previews.routing import portal_url, public_url, ticket_from_address
from cuttlefish.previews.tokens import (
    AUTH_PATH,
    COOKIE_NAME,
    LOGIN_PATH,
    InvalidPass,
    PassKind,
    PreviewPass,
    pass_key,
    sign_pass,
    verify_pass,
)
from cuttlefish.tracing import record_step

router = APIRouter()

# The states whose verified commit has a preview (the worker's PREVIEW_STATES).
PREVIEW_STATES = (State.PREVIEW_READY, State.EXPIRED_NO_RESPONSE)
ALREADY_ACTIVE = "The preview is already running or starting"


class PreviewView(BaseModel):
    """A ticket's latest preview."""

    state: Literal["none", "requested", "starting", "running", "stopped", "failed"]
    open_url: str | None  # the link that signs the visitor in; set while it runs
    address: str | None  # where it is, to show
    started_at: datetime | None
    ready_at: datetime | None
    expires_at: datetime | None
    stopped_at: datetime | None
    stop_reason: str | None  # in plain words
    can_recreate: bool  # the viewer may ask for it to be started again
    error: str | None  # owner only: why it failed, with the end of its log


@router.get("/api/tickets/{ticket_id}/preview")
async def get_preview(
    ticket_id: int, user: CurrentUser, services: ServicesDep, db: DbSession
) -> PreviewView:
    ticket = await _ticket(db, ticket_id)
    return _view(ticket, await _latest(db, ticket_id), user, services)


@router.post("/api/tickets/{ticket_id}/preview", status_code=status.HTTP_202_ACCEPTED)
async def recreate_preview(
    ticket_id: int, user: CurrentUser, services: ServicesDep, db: DbSession
) -> PreviewView:
    """Ask for the preview to be started again (7.6). The worker starts it."""
    ticket = await _ticket(db, ticket_id, lock=True)
    if not _may_recreate(ticket, user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You can't do this to this ticket")
    if ticket.state not in PREVIEW_STATES:
        raise HTTPException(status.HTTP_409_CONFLICT, "This ticket has no fix to preview now")
    latest = await _latest(db, ticket_id)
    if latest is not None and latest.status in ACTIVE_PREVIEW_STATUSES:
        raise HTTPException(status.HTTP_409_CONFLICT, ALREADY_ACTIVE)
    preview = Preview(
        ticket_id=ticket_id,
        status=PreviewStatus.REQUESTED,
        address=preview_address(ticket_id, services.settings),
        requested_by_id=user.id,
    )
    db.add(preview)
    with record_step(
        db,
        ticket_id,
        "preview_requested",
        words.requested(user.name),
        Visibility.REQUESTER,
        {"user": user.id},
    ):
        pass
    try:
        await db.commit()
    except IntegrityError:  # asked twice at once: the other request won
        raise HTTPException(status.HTTP_409_CONFLICT, ALREADY_ACTIVE) from None
    return _view(ticket, preview, user, services)


@router.get("/api/tickets/{ticket_id}/preview/open")
async def open_preview(
    ticket_id: int, user: CurrentUser, services: ServicesDep, db: DbSession
) -> RedirectResponse:
    """Send a signed-in visitor into the preview (7.6)."""
    await _ticket(db, ticket_id)
    preview = await _latest(db, ticket_id)
    if preview is None or preview.status is not PreviewStatus.RUNNING:
        raise HTTPException(status.HTTP_409_CONFLICT, "The preview isn't running")
    now = services.clock()
    grant = PreviewPass(
        ticket_id=ticket_id,
        preview_id=preview.id,
        host=preview.address,
        user_id=user.id,
        expires=now + services.settings.preview_token_ttl_s,
    )
    token = sign_pass(grant, PassKind.LINK, _key(services), now)
    target = f"{public_url(preview.address, services.settings)}{AUTH_PATH}?token={token}"
    return RedirectResponse(target, status.HTTP_303_SEE_OTHER)


@router.get("/api/previews/auth", include_in_schema=False)
async def check_preview_request(request: Request, services: ServicesDep, db: DbSession) -> Response:
    """Traefik's forward auth: 2xx lets the request through to the preview; any other
    answer goes back to the visitor as it is, cookie and redirect included."""
    settings = services.settings
    forwarded_host = (request.headers.get("x-forwarded-host") or "").strip().lower()
    host = forwarded_host.split(":")[0]
    ticket_id = ticket_from_address(forwarded_host, settings)
    if ticket_id is None:
        return PlainTextResponse("Not a preview", status.HTTP_401_UNAUTHORIZED)
    to_portal = RedirectResponse(
        f"{portal_url(settings)}/tickets/{ticket_id}", status.HTTP_302_FOUND
    )
    now = services.clock()
    uri = urlsplit(request.headers.get("x-forwarded-uri") or "/")

    if uri.path == AUTH_PATH:
        token = (parse_qs(uri.query).get("token") or [""])[0]
        found = await _valid_pass(db, token, PassKind.LINK, host, ticket_id, services)
        if found is None:
            return to_portal
        grant, preview_expires = found
        expires = min(preview_expires, now + settings.session_max_age_s)
        cookie = PreviewPass(grant.ticket_id, grant.preview_id, host, grant.user_id, expires)
        # Absolute: Traefik resolves a relative one against the API's address, not the
        # preview's. The host was checked above to be one of this installation's previews.
        scheme = request.headers.get("x-forwarded-proto") or settings.preview_scheme
        login = f"{'https' if scheme == 'https' else 'http'}://{forwarded_host}{LOGIN_PATH}"
        response = RedirectResponse(login, status.HTTP_302_FOUND)
        response.set_cookie(
            COOKIE_NAME,
            sign_pass(cookie, PassKind.COOKIE, _key(services), now),
            max_age=max(int(expires - now), 0),
            path="/",
            secure=settings.cookie_secure,
            httponly=True,
            samesite="lax",
        )
        return response

    token = request.cookies.get(COOKIE_NAME, "")
    if await _valid_pass(db, token, PassKind.COOKIE, host, ticket_id, services) is None:
        return to_portal
    return Response(status_code=status.HTTP_204_NO_CONTENT)


async def _valid_pass(
    db: AsyncSession, token: str, kind: PassKind, host: str, ticket_id: int, services: Services
) -> tuple[PreviewPass, float] | None:
    """The pass and when its preview expires, if the pass is valid for this address and
    the preview it names is still running there."""
    if not token:
        return None
    now = services.clock()
    try:
        grant = verify_pass(token, kind, _key(services), now)
    except InvalidPass:
        return None
    if grant.host != host or grant.ticket_id != ticket_id:
        return None
    preview = await db.get(Preview, grant.preview_id)
    if (
        preview is None
        or preview.status is not PreviewStatus.RUNNING
        or preview.ticket_id != ticket_id
        or preview.address != host
        or preview.expires_at is None
        or preview.expires_at.timestamp() <= now
    ):
        return None
    return grant, preview.expires_at.timestamp()


async def _ticket(db: AsyncSession, ticket_id: int, *, lock: bool = False) -> Ticket:
    ticket = await db.get(Ticket, ticket_id, with_for_update=lock)
    if ticket is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No ticket {ticket_id}")
    return ticket


async def _latest(db: AsyncSession, ticket_id: int) -> Preview | None:
    return await db.scalar(
        select(Preview).where(Preview.ticket_id == ticket_id).order_by(Preview.id.desc()).limit(1)
    )


def _may_recreate(ticket: Ticket, user: User) -> bool:
    return user.role is UserRole.OWNER or ticket.requester_id == user.id


def _view(ticket: Ticket, preview: Preview | None, user: User, services: Services) -> PreviewView:
    active = preview is not None and preview.status in ACTIVE_PREVIEW_STATUSES
    can_recreate = ticket.state in PREVIEW_STATES and not active and _may_recreate(ticket, user)
    if preview is None:
        return PreviewView(
            state="none",
            open_url=None,
            address=None,
            started_at=None,
            ready_at=None,
            expires_at=None,
            stopped_at=None,
            stop_reason=None,
            can_recreate=can_recreate,
            error=None,
        )
    running = preview.status is PreviewStatus.RUNNING
    return PreviewView(
        state=preview.status.value,
        open_url=f"/api/tickets/{ticket.id}/preview/open" if running else None,
        address=public_url(preview.address, services.settings),
        started_at=preview.started_at,
        ready_at=preview.ready_at,
        expires_at=preview.expires_at,
        stopped_at=preview.stopped_at,
        stop_reason=words.STOPPED[preview.stop_reason] if preview.stop_reason else None,
        can_recreate=can_recreate,
        error=preview.error if user.role is UserRole.OWNER else None,
    )


def _key(services: Services) -> bytes:
    secret = services.settings.session_secret
    assert secret is not None  # noqa: S101  (create_app refuses to start without it)
    return pass_key(secret.get_secret_value())
