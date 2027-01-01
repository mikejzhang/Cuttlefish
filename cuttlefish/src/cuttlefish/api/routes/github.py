"""GitHub's webhook, and a ticket's pull request for the ticket page (7.7, ADR-0010).

`POST /api/github/webhook` is called by GitHub, not a person, so it has no session: it
checks the request's signature (HMAC-SHA256 of the body with the webhook secret, in
`X-Hub-Signature-256`) and answers 401 without a valid one. Only a closed pull request
matters; everything else is acknowledged and ignored. GitHub may deliver an event more
than once: applying it again changes nothing (`cuttlefish.github.tracking`).

`GET /api/tickets/{id}/pull-request` serves the ticket page's pull request panel
(interface L), to anyone who can see the ticket.
"""

import hashlib
import hmac
import logging
from datetime import datetime

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, ValidationError
from sqlalchemy import select

from cuttlefish.api.deps import CurrentUser, DbSession, ServicesDep
from cuttlefish.db.models import PullRequest, PullRequestStatus, Ticket
from cuttlefish.github.tracking import apply_closed

router = APIRouter(prefix="/api")

logger = logging.getLogger(__name__)

SIGNATURE_HEADER = "X-Hub-Signature-256"


class PullRequestView(BaseModel):
    """A ticket's pull request: *opening* until GitHub has numbered it."""

    status: PullRequestStatus
    number: int | None
    url: str | None
    branch: str
    large: bool
    closed_reason: str | None
    updated_at: datetime


@router.get("/tickets/{ticket_id}/pull-request")
async def get_pull_request(ticket_id: int, _: CurrentUser, db: DbSession) -> PullRequestView | None:
    """The ticket's pull request, or null if it has none (yet)."""
    if await db.get(Ticket, ticket_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No ticket {ticket_id}")
    row = await db.scalar(select(PullRequest).where(PullRequest.ticket_id == ticket_id))
    if row is None:
        return None
    return PullRequestView(
        status=row.status,
        number=row.number,
        url=row.url,
        branch=row.branch,
        large=row.large,
        closed_reason=row.closed_reason,
        updated_at=row.updated_at,
    )


@router.post("/github/webhook", status_code=status.HTTP_204_NO_CONTENT)
async def webhook(request: Request, services: ServicesDep) -> Response:
    settings = services.settings
    if settings.github_webhook_secret is None or services.github is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "GitHub isn't configured")
    body = await request.body()
    secret = settings.github_webhook_secret.get_secret_value().encode()
    expected = "sha256=" + hmac.new(secret, body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, request.headers.get(SIGNATURE_HEADER, "")):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Bad signature")

    if request.headers.get("X-GitHub-Event") != "pull_request":
        return Response(status_code=status.HTTP_204_NO_CONTENT)  # ping and anything else
    try:
        event = _PullRequestEvent.model_validate_json(body)
    except ValidationError as error:
        unreadable = status.HTTP_422_UNPROCESSABLE_CONTENT
        raise HTTPException(unreadable, "Not a pull request event") from error
    if event.action != "closed":
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    if event.repository.full_name.lower() != (settings.github_repository or "").lower():
        logger.warning("Ignoring a webhook for another repository, %s", event.repository.full_name)
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    assert services.sessions is not None  # noqa: S101  (set by the lifespan)
    await apply_closed(
        services.sessions,
        services.github,
        event.pull_request.number,
        merged=event.pull_request.merged,
        closed_by=event.sender.login if event.sender else None,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class _User(BaseModel):
    login: str


class _Repository(BaseModel):
    full_name: str


class _PullRequest(BaseModel):
    number: int
    merged: bool = False


class _PullRequestEvent(BaseModel):
    """The parts of GitHub's `pull_request` event that matter here."""

    action: str
    pull_request: _PullRequest
    repository: _Repository
    sender: _User | None = None
