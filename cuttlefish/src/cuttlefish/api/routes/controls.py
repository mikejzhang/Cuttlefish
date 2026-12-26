"""The owner's controls (7.9) and the requester's resubmission (7.2).

Every action on a ticket is one `transition()`, in one database transaction. The move
comes from `api/actions.py`; whether it's allowed is the lifecycle's rule, and a refusal
(`TransitionNotAllowed`) is answered with 409 by the app's handler.

`transition()` re-reads the ticket's row with a lock, replacing any unsaved changes on
it, so it runs first and anything else written to the ticket comes after it.

The owner's note from *retry*, *send back* or *override triage* is the reason of the
move into *Queued*, which is how the agent receives it (milestone 3 interface A).

Bodies are JSON. A cross-site page can't send JSON without a CORS preflight, which the
API never grants, on top of the session cookie being `SameSite=Lax`.
"""

import asyncio
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import UploadFile

from cuttlefish.api.actions import Action, may_take, move_for
from cuttlefish.api.deps import CurrentUser, DbSession, Owner, ServicesDep
from cuttlefish.api.routes.tickets import (
    TEXT_KINDS,
    SubmissionErrors,
    SubmissionRejected,
    ticket_cost,
)
from cuttlefish.db.models import OwnerSettings, Screenshot, Ticket, User
from cuttlefish.lifecycle.transitions import transition
from cuttlefish.request_types import FieldError, FieldKind, InvalidSubmission, validate_submission

router = APIRouter(prefix="/api")

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]

RETRIED = "Retried by the owner"
RESUBMITTED = "Resubmitted with more detail"


class Pipeline(BaseModel):
    paused: bool


class Reason(BaseModel):
    reason: Text


class Note(BaseModel):
    note: Text


class Retry(BaseModel):
    note: Text | None = None
    spend_limit_usd: Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=6)] | None = None


class Done(BaseModel):
    """The ticket after the action, so the page can show it at once."""

    id: int
    state: str


@router.get("/pipeline")
async def get_pipeline(_: CurrentUser, db: DbSession) -> Pipeline:
    """Whether the pipeline is paused; everyone sees the banner (7.9)."""
    paused = await db.scalar(select(OwnerSettings.paused).where(OwnerSettings.id == 1))
    return Pipeline(paused=bool(paused))


@router.put("/pipeline")
async def set_pipeline(body: Pipeline, _: Owner, db: DbSession) -> Pipeline:
    """Pause or unpause the pipeline (7.9). The worker reads the flag before each step
    and stops after the current one (ARCHITECTURE 4.4)."""
    # Locked as the queue locks it when claiming (lifecycle/queue.py), so a claim and a
    # pause can't interleave.
    settings = await db.scalar(select(OwnerSettings).where(OwnerSettings.id == 1).with_for_update())
    if settings is None:
        raise RuntimeError("The settings row is missing; run the migrations")
    settings.paused = body.paused
    await db.commit()
    return Pipeline(paused=settings.paused)


@router.post("/tickets/{ticket_id}/cancel")
async def cancel(ticket_id: int, body: Reason, user: Owner, db: DbSession) -> Done:
    """Cancel any ticket that isn't final and hasn't been approved (section 8)."""
    ticket = await _ticket(db, ticket_id)
    return await _act(db, ticket, user, Action.CANCEL, body.reason)


@router.post("/tickets/{ticket_id}/retry")
async def retry(ticket_id: int, body: Retry, user: Owner, db: DbSession) -> Done:
    """Retry a *Failed* ticket (7.9), with an optional note and a new spend limit, which
    must be above what it has spent: spend carries over."""
    ticket = await _ticket(db, ticket_id)
    if body.spend_limit_usd is not None:
        spent = (await ticket_cost(db, ticket)).spent_usd
        if body.spend_limit_usd <= spent:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                f"The new spend limit must be more than the US${spent:.2f} already spent",
            )
    done = await _act(db, ticket, user, Action.RETRY, body.note or RETRIED, commit=False)
    if body.spend_limit_usd is not None:
        ticket.spend_limit_usd = body.spend_limit_usd
    await db.commit()
    return done


@router.post("/tickets/{ticket_id}/send-back")
async def send_back(ticket_id: int, body: Note, user: Owner, db: DbSession) -> Done:
    """Send a *Needs owner* ticket back to implementing, with a note (7.4a)."""
    ticket = await _ticket(db, ticket_id)
    return await _act(db, ticket, user, Action.SEND_BACK, body.note)


@router.post("/tickets/{ticket_id}/override-triage")
async def override_triage(ticket_id: int, body: Reason, user: Owner, db: DbSession) -> Done:
    """Treat a ticket triage turned away as actionable (7.2)."""
    ticket = await _ticket(db, ticket_id)
    return await _act(db, ticket, user, Action.OVERRIDE_TRIAGE, body.reason)


@router.post(
    "/tickets/{ticket_id}/resubmit",
    responses={422: {"model": SubmissionErrors, "description": "Problems with the fields"}},
)
async def resubmit(
    ticket_id: int, request: Request, user: CurrentUser, services: ServicesDep, db: DbSession
) -> Done:
    """The requester edits the report after *Needs more info* and sends it again (7.2):
    the text fields as `multipart/form-data`, like the intake form. Any screenshot stays
    as it was. The text is checked and redacted again, then triaged again; the rules
    close the ticket instead once its resubmission limit is used up.
    """
    ticket = await _ticket(db, ticket_id)
    if not may_take(user, ticket, Action.RESUBMIT):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the person who filed it can resubmit")
    if await move_for(db, ticket, Action.RESUBMIT) is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Only tickets needing more info can be resubmitted"
        )
    request_type = services.request_types.get(ticket.request_type)
    if request_type is None:
        raise HTTPException(status.HTTP_409_CONFLICT, f"No request type {ticket.request_type!r}")

    kinds = {field.name: field.kind for field in request_type.fields}
    texts: dict[str, object] = {}
    errors: list[FieldError] = []
    async with request.form(max_files=1, max_fields=len(kinds) + 10) as form:
        for name, value in form.multi_items():
            if isinstance(value, UploadFile) or kinds.get(name) is FieldKind.IMAGE:
                if isinstance(value, UploadFile) and value.filename:
                    errors.append(FieldError(name, "Files can't be changed when resubmitting"))
                continue
            texts[name] = value
    # A screenshot already on the ticket still counts for the type's image fields.
    if await _has_screenshot(db, ticket.id):
        texts |= {name: "(image)" for name, kind in kinds.items() if kind is FieldKind.IMAGE}
    values: dict[str, str] = {}
    try:
        values = validate_submission(request_type, texts)
    except InvalidSubmission as invalid:
        errors.extend(invalid.errors)
    if errors:
        raise SubmissionRejected(errors)

    text_values = {name: value for name, value in values.items() if kinds.get(name) in TEXT_KINDS}
    assert services.redactor is not None, "the app's lifespan loads the redactor"  # noqa: S101
    redacted = await asyncio.to_thread(services.redactor.redact_all, text_values)
    done = await _act(db, ticket, user, Action.RESUBMIT, RESUBMITTED, commit=False)
    ticket.intake = redacted
    await db.commit()
    return done


async def _ticket(db: AsyncSession, ticket_id: int) -> Ticket:
    ticket = await db.get(Ticket, ticket_id)
    if ticket is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No ticket {ticket_id}")
    return ticket


async def _act(
    db: AsyncSession,
    ticket: Ticket,
    user: User,
    action: Action,
    reason: str,
    *,
    commit: bool = True,
) -> Done:
    """Make the action's move. 409 if it has none from this state, or the rules refuse it."""
    if not may_take(user, ticket, action):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You can't do this to this ticket")
    move = await move_for(db, ticket, action)
    if move is None:
        what = action.value.replace("_", " ")
        state = ticket.state.value.replace("_", " ")
        raise HTTPException(status.HTTP_409_CONFLICT, f"Can't {what} a ticket that is {state}")
    moved = await transition(
        db, ticket, move.to_state, reason, move.actor, queued_for=move.queued_for
    )
    if commit:
        await db.commit()
    return Done(id=moved.id, state=moved.state.value)


async def _has_screenshot(db: AsyncSession, ticket_id: int) -> bool:
    return bool(await db.scalar(select(exists().where(Screenshot.ticket_id == ticket_id))))
