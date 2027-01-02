"""Tickets: filing a report (spec 7.1) and following it (7.8).

Everyone signed in sees every ticket and its status (7.1). What differs is the detail:
requesters see the timeline's requester events and the report; the owner also sees
owner-only events with their data, the running cost, who filed it and any screenshot
(spec 9: screenshots aren't redacted, so only the owner sees them).
"""

import asyncio
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from pydantic import BaseModel
from sqlalchemy import Select, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer
from starlette.datastructures import UploadFile

from cuttlefish.api.actions import Action, allowed_actions
from cuttlefish.api.deps import CurrentUser, DbSession, Owner, ServicesDep
from cuttlefish.api.runs import (
    AcceptanceTestOut,
    StageTime,
    acceptance_test,
    needs_owner_evidence,
    stage_times,
)
from cuttlefish.db.models import (
    ModelCall,
    Rejection,
    RejectionStatus,
    Screenshot,
    Ticket,
    TimelineEvent,
    User,
    UserRole,
    Visibility,
)
from cuttlefish.lifecycle.states import Stage, State
from cuttlefish.lifecycle.transitions import LABELS, STAGE_LABELS, create_ticket
from cuttlefish.request_types import (
    FieldError,
    FieldKind,
    InvalidSubmission,
    RequestType,
    validate_submission,
)

router = APIRouter(prefix="/api")

TEXT_KINDS = frozenset({FieldKind.TEXT, FieldKind.LONG_TEXT})


class SubmissionRejected(Exception):  # noqa: N818  (reads better at the raise site)
    """A report with problems in its fields; answered with 422 and one error per field."""

    def __init__(self, errors: list[FieldError]) -> None:
        self.errors = errors
        super().__init__("; ".join(error.message for error in errors))


class FieldErrorOut(BaseModel):
    field: str
    message: str


class SubmissionErrors(BaseModel):
    errors: list[FieldErrorOut]


class TicketCreated(BaseModel):
    id: int


class TicketSummary(BaseModel):
    id: int
    title: str
    request_type: str
    state: State
    queued_for: Stage | None
    state_label: str
    created_at: datetime
    updated_at: datetime
    mine: bool
    requester_name: str | None  # owner only
    system_fault: bool | None  # owner only: failed because the system couldn't run it (7.4)
    # Owner only: a rejection comment is flagged for the owner to settle (7.7).
    comment_to_review: bool | None


class FieldValue(BaseModel):
    name: str
    label: str
    value: str


class TimelineEntry(BaseModel):
    id: int
    kind: str
    message: str
    visibility: Visibility
    created_at: datetime
    data: dict[str, Any] | None  # owner only


class Cost(BaseModel):
    spent_usd: Decimal
    limit_usd: Decimal


class Requester(BaseModel):
    name: str
    email: str


class TicketDetail(BaseModel):
    id: int
    request_type: str
    state: State
    queued_for: Stage | None
    state_label: str
    triage_reason: str | None
    duplicate_of_id: int | None
    created_at: datetime
    updated_at: datetime
    mine: bool
    fields: list[FieldValue]
    timeline: list[TimelineEntry]
    actions: list[Action]  # what this viewer may do now (7.2, 7.9)
    stages: list[StageTime]  # time in each stage; its cost for the owner only (7.8)
    # Owner only; None for requesters.
    requester: Requester | None
    cost: Cost | None
    screenshot_ids: list[int] | None
    acceptance_test: AcceptanceTestOut | None
    needs_owner_evidence: str | None  # while in *Needs owner* (7.4a)
    system_fault: bool | None  # owner only: failed because the system couldn't run it (7.4)


def state_label(state: State, queued_for: Stage | None) -> str:
    """The state as the spec writes it, for example "Queued, to implement" (section 8)."""
    if state is State.QUEUED and queued_for is not None:
        return f"Queued, to {STAGE_LABELS[queued_for]}"
    return LABELS[state]


def visible_events(ticket_id: int, *, is_owner: bool) -> Select[TimelineEvent]:
    """The ticket's timeline events the viewer may see: all for the owner, requester
    events for everyone else (7.8). Used by the ticket page and its live stream alike."""
    query = select(TimelineEvent).where(TimelineEvent.ticket_id == ticket_id)
    if not is_owner:
        query = query.where(TimelineEvent.visibility == Visibility.REQUESTER)
    return query


def timeline_entry(event: TimelineEvent, *, is_owner: bool) -> TimelineEntry:
    """An event as the viewer sees it: only the owner sees its data."""
    return TimelineEntry(
        id=event.id,
        kind=event.kind,
        message=event.message,
        visibility=event.visibility,
        created_at=event.created_at,
        data=event.data if is_owner else None,
    )


async def ticket_cost(db: AsyncSession, ticket: Ticket) -> Cost:
    """The ticket's spend so far, the sum of its model calls (section 8), and its limit."""
    spent = await db.scalar(
        select(func.coalesce(func.sum(ModelCall.cost_usd), 0)).where(
            ModelCall.ticket_id == ticket.id
        )
    )
    return Cost(spent_usd=Decimal(spent or 0), limit_usd=ticket.spend_limit_usd)


@router.post(
    "/tickets",
    status_code=status.HTTP_201_CREATED,
    responses={422: {"model": SubmissionErrors, "description": "Problems with the fields"}},
)
async def file_report(
    request: Request,
    user: CurrentUser,
    services: ServicesDep,
    db: DbSession,
    type_name: Annotated[str, Query(alias="type")] = "bug",
) -> TicketCreated:
    """File a report as `multipart/form-data`: the type's fields, image fields as files.

    The text fields are checked against the type, then redacted (ADR-0012), then stored
    on a new ticket in *Received*. Images are stored as-is, for the owner only.
    """
    request_type = services.request_types.get(type_name)
    if request_type is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No request type {type_name!r}")
    image_fields = {
        field.name: field for field in request_type.fields if field.kind is FieldKind.IMAGE
    }
    labels = {field.name: field.label for field in request_type.fields}

    texts: dict[str, object] = {}
    images: dict[str, tuple[str, bytes]] = {}
    errors: list[FieldError] = []
    max_bytes = services.settings.screenshot_max_bytes
    async with request.form(
        max_files=max(len(image_fields), 1), max_fields=len(request_type.fields) + 10
    ) as form:
        for name, value in form.multi_items():
            if not isinstance(value, UploadFile):
                if name in image_fields and value == "":
                    continue  # a file input left empty, sent without a filename
                if name in image_fields:
                    errors.append(FieldError(name, f"{labels[name]} must be an image file"))
                else:
                    texts[name] = value
                continue
            if name not in image_fields:
                errors.append(FieldError(name, f"{name} doesn't take a file"))
                continue
            data = await value.read(max_bytes + 1)
            if not data and not value.filename:
                continue  # a file input left empty
            image, error = _check_image(data, labels[name], max_bytes)
            if error:
                errors.append(FieldError(name, error))
            elif image:
                images[name] = image

    # Images stand in as text so the type's required fields are checked in one place.
    submitted = {**texts, **dict.fromkeys(images, "(image)")}
    values: dict[str, str] = {}
    try:
        values = validate_submission(request_type, submitted)
    except InvalidSubmission as invalid:
        errors.extend(invalid.errors)
    if errors:
        raise SubmissionRejected(_in_field_order(request_type, errors))

    text_values = {
        name: value for name, value in values.items() if _kind(request_type, name) in TEXT_KINDS
    }
    assert services.redactor is not None, "the app's lifespan loads the redactor"  # noqa: S101
    redacted = await asyncio.to_thread(services.redactor.redact_all, text_values)

    ticket = await create_ticket(db, request_type, redacted, requester_id=user.id)
    for content_type, data in images.values():
        db.add(
            Screenshot(
                ticket_id=ticket.id, content_type=content_type, size_bytes=len(data), data=data
            )
        )
    await db.commit()
    return TicketCreated(id=ticket.id)


@router.get("/tickets")
async def list_tickets(
    user: CurrentUser,
    db: DbSession,
    state: Annotated[list[State] | None, Query()] = None,
    type_name: Annotated[str | None, Query(alias="type")] = None,
    comment_to_review: bool = False,
) -> list[TicketSummary]:
    """Every ticket, newest first (7.1), optionally only those in the given states or type.

    The owner can also ask for only the tickets with a rejection comment flagged for
    them (7.7, 7.9). Requesters can't: which comments are flagged is the owner's view.
    """
    is_owner = user.role is UserRole.OWNER
    if comment_to_review and not is_owner:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the owner can do this")
    flagged = exists().where(
        Rejection.ticket_id == Ticket.id, Rejection.status == RejectionStatus.FLAGGED
    )
    query = (
        select(Ticket, User.name, flagged)
        .outerjoin(User, Ticket.requester_id == User.id)
        .order_by(Ticket.id.desc())
    )
    if state:
        query = query.where(Ticket.state.in_(state))
    if type_name:
        query = query.where(Ticket.request_type == type_name)
    if comment_to_review:
        query = query.where(flagged)
    rows = await db.execute(query)
    return [
        TicketSummary(
            id=ticket.id,
            title=_title(ticket),
            request_type=ticket.request_type,
            state=ticket.state,
            queued_for=ticket.queued_for,
            state_label=state_label(ticket.state, ticket.queued_for),
            created_at=ticket.created_at,
            updated_at=ticket.updated_at,
            mine=ticket.requester_id == user.id,
            requester_name=requester_name if is_owner else None,
            system_fault=ticket.system_fault if is_owner else None,
            comment_to_review=has_flagged if is_owner else None,
        )
        for ticket, requester_name, has_flagged in rows
    ]


@router.get("/tickets/{ticket_id}")
async def get_ticket(
    ticket_id: int, user: CurrentUser, services: ServicesDep, db: DbSession
) -> TicketDetail:
    ticket = await db.get(Ticket, ticket_id)
    if ticket is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No ticket {ticket_id}")
    is_owner = user.role is UserRole.OWNER

    events = visible_events(ticket.id, is_owner=is_owner).order_by(TimelineEvent.id)
    timeline = [timeline_entry(event, is_owner=is_owner) for event in await db.scalars(events)]

    requester = cost = screenshot_ids = test = evidence = None
    if is_owner:
        test = await acceptance_test(db, ticket.id)
        evidence = await needs_owner_evidence(db, ticket)
        requester = await _requester(db, ticket)
        cost = await ticket_cost(db, ticket)
        screenshot_ids = list(
            await db.scalars(
                select(Screenshot.id)
                .where(Screenshot.ticket_id == ticket.id)
                .order_by(Screenshot.id)
            )
        )

    return TicketDetail(
        id=ticket.id,
        request_type=ticket.request_type,
        state=ticket.state,
        queued_for=ticket.queued_for,
        state_label=state_label(ticket.state, ticket.queued_for),
        triage_reason=ticket.triage_reason,
        duplicate_of_id=ticket.duplicate_of_id,
        created_at=ticket.created_at,
        updated_at=ticket.updated_at,
        mine=ticket.requester_id == user.id,
        fields=_field_values(services.request_types.get(ticket.request_type), ticket.intake),
        timeline=timeline,
        actions=await allowed_actions(db, ticket, user),
        stages=await stage_times(db, ticket, is_owner=is_owner),
        requester=requester,
        cost=cost,
        screenshot_ids=screenshot_ids,
        acceptance_test=test,
        needs_owner_evidence=evidence,
        system_fault=ticket.system_fault if is_owner else None,
    )


@router.get("/tickets/{ticket_id}/screenshots/{screenshot_id}")
async def get_screenshot(ticket_id: int, screenshot_id: int, _: Owner, db: DbSession) -> Response:
    screenshot = await db.scalar(
        select(Screenshot)
        .where(Screenshot.id == screenshot_id, Screenshot.ticket_id == ticket_id)
        .options(undefer(Screenshot.data))
    )
    if screenshot is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such screenshot")
    return Response(
        screenshot.data,
        media_type=screenshot.content_type,
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


def _check_image(
    data: bytes, label: str, max_bytes: int
) -> tuple[tuple[str, bytes] | None, str | None]:
    """The image's type and bytes, or the error to show. The type comes from the bytes,
    not the browser's claim, so nothing but an image is ever served back."""
    if len(data) > max_bytes:
        return None, f"{label} must be at most {max_bytes // (1024 * 1024)} MB"
    content_type = _image_type(data)
    if content_type is None:
        return None, f"{label} must be a PNG, JPEG or WebP image"
    return (content_type, data), None


def _image_type(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def _kind(request_type: RequestType, name: str) -> FieldKind | None:
    return next((field.kind for field in request_type.fields if field.name == name), None)


def _in_field_order(request_type: RequestType, errors: list[FieldError]) -> list[FieldError]:
    order = [field.name for field in request_type.fields]
    unique = {error.field: error for error in reversed(errors)}  # the first error per field
    return sorted(
        unique.values(),
        key=lambda e: order.index(e.field) if e.field in order else len(order),
    )


def _title(ticket: Ticket) -> str:
    title = ticket.intake.get("title")
    return title if isinstance(title, str) else f"{ticket.request_type.title()} {ticket.id}"


def _field_values(request_type: RequestType | None, intake: dict[str, Any]) -> list[FieldValue]:
    """The report's fields in the type's order, then any the type no longer has."""
    fields = request_type.fields if request_type else ()
    known = [
        FieldValue(name=field.name, label=field.label, value=str(intake[field.name]))
        for field in fields
        if field.name in intake
    ]
    names = {field.name for field in fields}
    extra = [
        FieldValue(name=name, label=name, value=str(value))
        for name, value in intake.items()
        if name not in names
    ]
    return known + extra


async def _requester(db: DbSession, ticket: Ticket) -> Requester | None:
    if ticket.requester_id is None:
        return None
    user = await db.get(User, ticket.requester_id)
    return Requester(name=user.name, email=user.email) if user else None
