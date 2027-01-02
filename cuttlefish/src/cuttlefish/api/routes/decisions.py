"""Deciding on a verified change (spec 7.7): approve, reject, settle a flagged comment,
switch a rejection's route, and what the ticket page shows (PLAN.md interfaces K and L).

**Who decides (interface K).** From *Preview ready*, the owner's approval mode says who:
*requester confirms*, the ticket's requester; *owner decides alone*, the owner; *either
can approve*, either of them. From *Expired, no response*, and while a rejection
comment is flagged for the owner, only the owner decides, in every mode (spec 0.15).
Anyone else gets 403; a ticket in the wrong state, or with a comment still open, 409.

**Approving** brings the API's mirror of the target app up to date (interface G), then
queues the ticket for *Re-verifying* on that latest code. If GitHub can't be reached,
the ticket stays where it is and the approver can try again. While the pipeline is
paused, an approved ticket waits in the queue (7.9). The owner may approve while a
comment is flagged for them, which settles the comment.

**Rejecting** records the comment, redacted like a report (spec 9), as a `rejections`
row *waiting* for the worker's decision loop to classify it; the ticket doesn't move
yet, and nobody decides while a comment is open. The loop sends the ticket back, or
flags the comment for the owner (`cuttlefish.worker.decisions`).

**The owner settles a flagged comment**: as one of the two rejections, with an optional
note for the agent; or by dismissing it with a message telling the requester why, so
they can decide again; or by approving the change anyway.

**The owner switches a rejection's route** (*Queued* → *Queued*, section 8) while the
ticket waits in the queue because of it. Once the agent claims it, the move is refused:
`transition()` locks the ticket's row, so the claim and the switch can't interleave.

**The change's size** is recorded by the worker when the ticket reaches *Preview ready*,
in an owner-visible `change_size` event (interface H). The owner's view of the decision
carries it, so the ticket page can mark a large change prominently.

Every change is written with a timeline event, so the live stream refreshes the page
(interface L).
"""

import asyncio
from datetime import UTC, datetime
from typing import Annotated, Literal, Self

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, StringConstraints, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from cuttlefish.api.deps import CurrentUser, DbSession, Owner, ServicesDep
from cuttlefish.db.models import (
    ApprovalMode,
    OwnerSettings,
    Rejection,
    RejectionClass,
    RejectionStatus,
    Ticket,
    TicketTransition,
    TimelineEvent,
    User,
    UserRole,
    Visibility,
)
from cuttlefish.github.app import GitHubError
from cuttlefish.github.mirror import refresh_mirror
from cuttlefish.lifecycle.settings import load_owner_settings
from cuttlefish.lifecycle.states import Actor, Stage, State
from cuttlefish.lifecycle.transitions import transition
from cuttlefish.sandbox.git import GitError
from cuttlefish.tracing import record_step
from cuttlefish.worker.agent import CHANGE_SIZE_EVENT, DECIDING_STATES
from cuttlefish.worker.decisions import locked_ticket, settle

router = APIRouter(prefix="/api")

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]

OPEN = (RejectionStatus.WAITING, RejectionStatus.FLAGGED)
ROUTE_LABELS = {Stage.IMPLEMENT: '"the fix is wrong"', Stage.SPECIFY: '"you misunderstood the bug"'}


class Reject(BaseModel):
    comment: Text


class Resolve(BaseModel):
    """How the owner settles a flagged comment: a route, with an optional note for the
    agent, or a dismissal, with a message for the requester."""

    route: Literal["implement", "specify", "dismiss"]
    note: Text | None = None
    message: Text | None = None

    @model_validator(mode="after")
    def _fits_the_route(self) -> Self:
        if self.route == "dismiss" and self.message is None:
            raise ValueError("Dismissing a comment needs a message for the requester")
        if self.route == "dismiss" and self.note is not None:
            raise ValueError("A note for the agent only goes with a route")
        if self.route != "dismiss" and self.message is not None:
            raise ValueError("A message for the requester only goes with a dismissal")
        return self


class Reroute(BaseModel):
    stage: Literal["implement", "specify"]
    note: Text


class RejectionView(BaseModel):
    id: int
    author: Literal["requester", "owner"]
    comment: str
    status: RejectionStatus
    classification: RejectionClass | None
    classification_reason: str | None
    route: Stage | None
    # The owner's message to the requester (dismissed), or, for the owner, their note
    # for the agent.
    owner_note: str | None
    created_at: datetime
    settled_at: datetime | None


class ChangeSizeView(BaseModel):
    """The verified change's size, without the acceptance tests folder (7.7)."""

    files: int
    lines: int  # added plus removed
    large: bool
    # The owner's threshold when the size was measured.
    large_change_files: int
    large_change_lines: int


class Decision(BaseModel):
    """What the ticket page shows about deciding on the change (interface L)."""

    state: State
    approval_mode: ApprovalMode
    who_decides: str | None  # in words, while a decision is due
    can_approve: bool
    can_reject: bool
    can_resolve: bool  # the owner, with a flagged comment
    can_reroute: bool  # the owner, while a rejection waits in the queue
    rejections_used: int
    rejection_limit: int
    rejections: list[RejectionView]  # oldest first
    change_size: ChangeSizeView | None  # the owner's, while a decision is due


@router.get("/tickets/{ticket_id}/decision")
async def get_decision(ticket_id: int, user: CurrentUser, db: DbSession) -> Decision:
    return await _decision(db, await _ticket(db, ticket_id), user)


@router.post("/tickets/{ticket_id}/approve")
async def approve(
    ticket_id: int, user: CurrentUser, services: ServicesDep, db: DbSession
) -> Decision:
    """Approve the change (7.7): queue it for *Re-verifying* on the latest code."""
    await _check_approve(db, await _ticket(db, ticket_id), user)
    await db.commit()  # hold no transaction open while GitHub is called
    try:
        head = await refresh_mirror(services.settings, app=services.github)
    except (GitHubError, GitError) as error:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            "Couldn't fetch the latest code from GitHub, so the change wasn't approved. "
            "Try again in a moment.",
        ) from error

    ticket = await _locked(db, ticket_id)  # checked again under the lock, freshly read
    flagged = await _check_approve(db, ticket, user)
    actor = Actor.OWNER if user.role is UserRole.OWNER else Actor.REQUESTER
    if flagged is not None:
        flagged.status = RejectionStatus.DISMISSED
        flagged.settled_at = datetime.now(UTC)
        with record_step(
            db, ticket_id, "rejection_dismissed",
            "The owner approved the change without acting on the rejection comment",
            Visibility.REQUESTER, {"rejection_id": flagged.id, "approved": True},
        ):  # fmt: skip
            pass
    by = "the owner" if actor is Actor.OWNER else "the person who reported the bug"
    await transition(
        db, ticket, State.QUEUED, f"Approved by {by}", actor, queued_for=Stage.RE_VERIFY
    )
    if head is not None:
        with record_step(
            db, ticket_id, "mirror_refreshed",
            f"The latest code, {head[:12]}, will be used to re-verify the change",
            Visibility.OWNER, {"commit": head},
        ):  # fmt: skip
            pass
    await db.commit()
    return await _decision(db, ticket, user)


async def _decision(db: AsyncSession, ticket: Ticket, user: User) -> Decision:
    ticket_id = ticket.id
    settings = await load_owner_settings(db)
    rejections = list(
        (
            await db.scalars(
                select(Rejection).where(Rejection.ticket_id == ticket_id).order_by(Rejection.id)
            )
        ).all()
    )
    open_one = next((each for each in rejections if each.status in OPEN), None)
    is_owner = user.role is UserRole.OWNER
    deciding = ticket.state in DECIDING_STATES
    flagged = open_one is not None and open_one.status is RejectionStatus.FLAGGED
    return Decision(
        state=ticket.state,
        approval_mode=settings.approval_mode,
        who_decides=_who_decides(ticket, settings.approval_mode, open_one) if deciding else None,
        can_approve=deciding
        and (open_one is None or flagged)
        and _may_decide(user, ticket, settings.approval_mode, flagged=flagged),
        can_reject=deciding
        and open_one is None
        and _may_decide(user, ticket, settings.approval_mode, flagged=False),
        can_resolve=is_owner
        and open_one is not None
        and open_one.status is RejectionStatus.FLAGGED,
        can_reroute=is_owner and await _rerouting(db, ticket) is not None,
        rejections_used=ticket.rejections,
        rejection_limit=settings.rejection_limit,
        rejections=[_view(each, is_owner) for each in rejections],
        change_size=await _change_size(db, ticket, settings) if is_owner and deciding else None,
    )


async def _change_size(
    db: AsyncSession, ticket: Ticket, settings: OwnerSettings
) -> ChangeSizeView | None:
    """The size recorded when the ticket last reached *Preview ready*."""
    data = await db.scalar(
        select(TimelineEvent.data)
        .where(TimelineEvent.ticket_id == ticket.id, TimelineEvent.kind == CHANGE_SIZE_EVENT)
        .order_by(TimelineEvent.id.desc())
        .limit(1)
    )
    if data is None:
        return None
    return ChangeSizeView(
        files=data["files_changed"],
        lines=data["lines_changed"],
        large=data["large"],
        large_change_files=data.get("large_change_files", settings.large_change_files),
        large_change_lines=data.get("large_change_lines", settings.large_change_lines),
    )


@router.post("/tickets/{ticket_id}/reject", status_code=status.HTTP_201_CREATED)
async def reject(
    ticket_id: int, body: Reject, user: CurrentUser, services: ServicesDep, db: DbSession
) -> RejectionView:
    """Reject the change with a comment (7.7), to be classified by the worker."""
    await _check_reject(db, await _ticket(db, ticket_id), user)
    assert services.redactor is not None, "the app's lifespan loads the redactor"  # noqa: S101
    comment = await asyncio.to_thread(services.redactor.redact, body.comment)

    ticket = await _locked(db, ticket_id)  # checked again under the lock, freshly read
    await _check_reject(db, ticket, user)
    rejection = Rejection(
        ticket_id=ticket_id,
        author_id=user.id,
        actor=Actor.OWNER if user.role is UserRole.OWNER else Actor.REQUESTER,
        from_state=ticket.state,
        comment=comment,
        status=RejectionStatus.WAITING,
    )
    db.add(rejection)
    try:
        await db.flush()
    except IntegrityError as clash:  # another comment got in first
        raise HTTPException(
            status.HTTP_409_CONFLICT, "A rejection comment is already open"
        ) from clash
    with record_step(
        db, ticket_id, "rejection_received",
        "The change was rejected with a comment, which is being read",
        Visibility.REQUESTER, {"rejection_id": rejection.id},
    ):  # fmt: skip
        pass
    await db.commit()
    await db.refresh(rejection)
    return _view(rejection, user.role is UserRole.OWNER)


@router.post("/tickets/{ticket_id}/rejections/{rejection_id}/resolve")
async def resolve(
    ticket_id: int, rejection_id: int, body: Resolve, _: Owner, db: DbSession
) -> RejectionView:
    """Settle a comment flagged for the owner (7.7)."""
    ticket = await _locked(db, ticket_id)
    rejection = await db.scalar(
        select(Rejection)
        .where(Rejection.id == rejection_id, Rejection.ticket_id == ticket_id)
        .with_for_update()
    )
    if rejection is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, f"No rejection {rejection_id} on this ticket"
        )
    if rejection.status is not RejectionStatus.FLAGGED or ticket.state is not rejection.from_state:
        raise HTTPException(status.HTTP_409_CONFLICT, "Only a flagged comment can be resolved")

    if body.route == "dismiss":
        assert body.message is not None  # noqa: S101  (checked by the model)
        rejection.status = RejectionStatus.DISMISSED
        rejection.owner_note = body.message
        rejection.settled_at = datetime.now(UTC)
        with record_step(
            db, ticket_id, "rejection_dismissed",
            f"The owner dismissed the rejection comment: {body.message}",
            Visibility.REQUESTER, {"rejection_id": rejection_id},
        ):  # fmt: skip
            pass
    else:
        route = Stage(body.route)
        with record_step(
            db, ticket_id, "rejection_resolved",
            f"The owner read the comment as {ROUTE_LABELS[route]}",
            Visibility.REQUESTER, {"rejection_id": rejection_id, "route": route.value},
        ):  # fmt: skip
            pass
        await settle(db, ticket, rejection, route, Actor.OWNER, owner_note=body.note)
    await db.commit()
    await db.refresh(rejection)
    return _view(rejection, is_owner=True)


@router.post("/tickets/{ticket_id}/reroute")
async def reroute(ticket_id: int, body: Reroute, _: Owner, db: DbSession) -> RejectionView:
    """Switch a queued rejection to the other stage, until its run starts (7.7)."""
    ticket = await _locked(db, ticket_id)
    rejection = await _rerouting(db, ticket)
    if rejection is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Only a ticket waiting in the queue after a rejection can be switched",
        )
    stage = Stage(body.stage)
    if ticket.queued_for is stage:
        raise HTTPException(status.HTTP_409_CONFLICT, f"The ticket is already queued to {stage}")
    await transition(db, ticket, State.QUEUED, body.note, Actor.OWNER, queued_for=stage)
    rejection.route = stage
    await db.commit()
    await db.refresh(rejection)
    return _view(rejection, is_owner=True)


def _may_decide(user: User, ticket: Ticket, mode: ApprovalMode, *, flagged: bool) -> bool:
    """Interface K: whether `user` decides on this ticket's change."""
    is_owner = user.role is UserRole.OWNER
    is_requester = ticket.requester_id is not None and ticket.requester_id == user.id
    if flagged or ticket.state is State.EXPIRED_NO_RESPONSE:
        return is_owner
    match mode:
        case ApprovalMode.REQUESTER_CONFIRMS:
            return is_requester
        case ApprovalMode.OWNER_ALONE:
            return is_owner
        case ApprovalMode.EITHER:
            return is_owner or is_requester


def _who_decides(ticket: Ticket, mode: ApprovalMode, open_one: Rejection | None) -> str:
    if open_one is not None and open_one.status is RejectionStatus.WAITING:
        return "A rejection comment is being read."
    if open_one is not None:
        return "The owner is reviewing a rejection comment and decides what happens next."
    if ticket.state is State.EXPIRED_NO_RESPONSE:
        return "The owner decides, as the requester didn't decide in time."
    match mode:
        case ApprovalMode.REQUESTER_CONFIRMS:
            return "The person who reported the bug decides."
        case ApprovalMode.OWNER_ALONE:
            return "The owner decides."
        case ApprovalMode.EITHER:
            return "The person who reported the bug or the owner decides, whoever acts first."


async def _check_reject(db: AsyncSession, ticket: Ticket, user: User) -> None:
    mode = (await load_owner_settings(db)).approval_mode
    open_one = await _open(db, ticket.id)
    flagged = open_one is not None and open_one.status is RejectionStatus.FLAGGED
    if not _may_decide(user, ticket, mode, flagged=flagged):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You don't decide on this ticket's change")
    if ticket.state not in DECIDING_STATES:
        state = ticket.state.value.replace("_", " ")
        raise HTTPException(status.HTTP_409_CONFLICT, f"Can't reject a ticket that is {state}")
    if open_one is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "A rejection comment is already open")


async def _check_approve(db: AsyncSession, ticket: Ticket, user: User) -> Rejection | None:
    """Refuse an approval interface K doesn't allow; return the flagged comment the
    owner's approval settles, if any."""
    mode = (await load_owner_settings(db)).approval_mode
    open_one = await _open(db, ticket.id)
    flagged = open_one if open_one and open_one.status is RejectionStatus.FLAGGED else None
    if not _may_decide(user, ticket, mode, flagged=flagged is not None):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You don't decide on this ticket's change")
    if ticket.state not in DECIDING_STATES:
        state = ticket.state.value.replace("_", " ")
        raise HTTPException(status.HTTP_409_CONFLICT, f"Can't approve a ticket that is {state}")
    if open_one is not None and flagged is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "A rejection comment is being read")
    return flagged


async def _open(db: AsyncSession, ticket_id: int) -> Rejection | None:
    return await db.scalar(
        select(Rejection).where(Rejection.ticket_id == ticket_id, Rejection.status.in_(OPEN))
    )


async def _rerouting(db: AsyncSession, ticket: Ticket) -> Rejection | None:
    """The rejection whose route the owner may still switch: the ticket waits in the
    queue for implementing or specifying because of it (its latest move into *Queued*
    came from a deciding state, or from an earlier switch)."""
    if ticket.state is not State.QUEUED or ticket.queued_for not in ROUTE_LABELS:
        return None
    latest = await db.scalar(
        select(TicketTransition.from_state)
        .where(TicketTransition.ticket_id == ticket.id, TicketTransition.to_state == State.QUEUED)
        .order_by(TicketTransition.id.desc())
        .limit(1)
    )
    if latest is not State.QUEUED and latest not in DECIDING_STATES:
        return None
    return await db.scalar(
        select(Rejection)
        .where(Rejection.ticket_id == ticket.id, Rejection.status == RejectionStatus.SENT_BACK)
        .order_by(Rejection.id.desc())
        .limit(1)
    )


async def _ticket(db: AsyncSession, ticket_id: int) -> Ticket:
    ticket = await db.get(Ticket, ticket_id)
    if ticket is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No ticket {ticket_id}")
    return ticket


async def _locked(db: AsyncSession, ticket_id: int) -> Ticket:
    ticket = await locked_ticket(db, ticket_id)
    if ticket is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No ticket {ticket_id}")
    return ticket


def _view(rejection: Rejection, is_owner: bool) -> RejectionView:
    # The requester sees the owner's message when their comment was dismissed; the
    # owner's note for the agent stays the owner's.
    shown = is_owner or rejection.status is RejectionStatus.DISMISSED
    return RejectionView(
        id=rejection.id,
        author="owner" if rejection.actor is Actor.OWNER else "requester",
        comment=rejection.comment,
        status=rejection.status,
        classification=rejection.classification,
        classification_reason=rejection.classification_reason,
        route=rejection.route,
        owner_note=rejection.owner_note if shown else None,
        created_at=rejection.created_at,
        settled_at=rejection.settled_at,
    )
