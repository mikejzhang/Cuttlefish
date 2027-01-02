"""SQLAlchemy models. Alembic reads `Base.metadata` from here.

The tables from ARCHITECTURE.md section 7, added by the milestones that use them.
Still to come: previews.

Only `cuttlefish.lifecycle.transitions` writes `Ticket.state`, `queued_for`,
`queued_at` and the counters.
"""

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    LargeBinary,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from cuttlefish.db.base import Base
from cuttlefish.lifecycle.states import Actor, Stage, State

__all__ = [
    "AcceptanceTest",
    "ApprovalMode",
    "ApprovedChange",
    "Base",
    "ModelCall",
    "OwnerSettings",
    "Preview",
    "PreviewStatus",
    "PreviewStopReason",
    "PullRequest",
    "PullRequestStatus",
    "Rejection",
    "RejectionClass",
    "RejectionStatus",
    "Screenshot",
    "Ticket",
    "TicketTransition",
    "TimelineEvent",
    "User",
    "UserRole",
    "Visibility",
]


class Visibility(StrEnum):
    """Who sees a timeline event (7.8). Requester events are shown to the owner too."""

    REQUESTER = "requester"
    OWNER = "owner"


class UserRole(StrEnum):
    """A user's role in Cuttlefish (ADR-0009). The owner is named in the settings."""

    REQUESTER = "requester"
    OWNER = "owner"


class ApprovalMode(StrEnum):
    """Who approves a preview (7.7)."""

    REQUESTER_CONFIRMS = "requester_confirms"
    OWNER_ALONE = "owner_alone"
    EITHER = "either"


class PullRequestStatus(StrEnum):
    """Where a ticket's pull request is (7.7). *Opening* until GitHub has given it a
    number, so a crash part-way is finished, not repeated."""

    OPENING = "opening"
    OPEN = "open"
    MERGED = "merged"
    CLOSED = "closed"


class RejectionStatus(StrEnum):
    """Where a rejection comment is (7.7)."""

    WAITING = "waiting"  # to be classified by the decision loop
    FLAGGED = "flagged"  # for the owner: classified as anything else, or the call failed
    SENT_BACK = "sent_back"  # the ticket was queued to implement or specify
    FINAL = "final"  # it reached the rejection limit: *Rejected (final)*
    DISMISSED = "dismissed"  # the owner dismissed it, or approved the change anyway
    DROPPED = "dropped"  # the ticket moved on (say, cancelled) before it was settled


class RejectionClass(StrEnum):
    """What the classifier made of a rejection comment (7.7)."""

    FIX_IS_WRONG = "fix_is_wrong"
    MISUNDERSTOOD = "misunderstood"
    OTHER = "other"


def _values(enum: type[StrEnum]) -> list[str]:
    return [member.value for member in enum]


def _text_enum[E: StrEnum](enum: type[E], name: str) -> Enum:
    """Store an enum as its value in a text column with a CHECK constraint.

    Not a native Postgres enum: adding a value (a new state) is then a plain
    constraint change in a migration, not an `ALTER TYPE`.
    """
    return Enum(
        enum,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=32,
        values_callable=_values,
        validate_strings=True,
    )


_Timestamp = DateTime(timezone=True)
_Money = Numeric(12, 6)


class User(Base):
    """Someone signed in through the target app's identity token (ARCHITECTURE.md 8).

    Created on their first sign-in and updated on each one, so the name, email and role
    follow the target app and the owner setting.
    """

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    # The user's ID in the target app (the token's `sub`).
    external_id: Mapped[str] = mapped_column(String(255), unique=True)
    name: Mapped[str] = mapped_column(Text)
    email: Mapped[str] = mapped_column(Text)
    role: Mapped[UserRole] = mapped_column(_text_enum(UserRole, "role"))
    created_at: Mapped[datetime] = mapped_column(_Timestamp, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(_Timestamp, server_default=func.now())


class Ticket(Base):
    __tablename__ = "tickets"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    request_type: Mapped[str] = mapped_column(String(50))
    request_type_version: Mapped[int]
    intake: Mapped[dict[str, Any]] = mapped_column(JSONB)

    state: Mapped[State] = mapped_column(_text_enum(State, "state"))
    queued_for: Mapped[Stage | None] = mapped_column(_text_enum(Stage, "queued_for"))
    queued_at: Mapped[datetime | None] = mapped_column(_Timestamp)

    triage_reason: Mapped[str | None] = mapped_column(Text)
    duplicate_of_id: Mapped[int | None] = mapped_column(ForeignKey("tickets.id"))
    # Who filed it. None only for tickets made without the portal (tests, scripts).
    requester_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))

    attempts: Mapped[int] = mapped_column(server_default="0")
    rejections: Mapped[int] = mapped_column(server_default="0")
    resubmissions: Mapped[int] = mapped_column(server_default="0")
    # Failed because the system couldn't run its work (7.4); set and cleared by transition().
    system_fault: Mapped[bool] = mapped_column(server_default="false")
    spend_limit_usd: Mapped[Decimal] = mapped_column(_Money)
    base_commit: Mapped[str | None] = mapped_column(String(64))

    created_at: Mapped[datetime] = mapped_column(_Timestamp, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(_Timestamp, server_default=func.now())

    transitions: Mapped[list[TicketTransition]] = relationship(
        back_populates="ticket", order_by="TicketTransition.id", lazy="raise"
    )
    timeline: Mapped[list[TimelineEvent]] = relationship(
        back_populates="ticket", order_by="TimelineEvent.id", lazy="raise"
    )

    __table_args__ = (
        CheckConstraint(
            "(state = 'queued') = (queued_for IS NOT NULL AND queued_at IS NOT NULL)",
            name="queued_has_stage",
        ),
        CheckConstraint(
            "attempts >= 0 AND rejections >= 0 AND resubmissions >= 0",
            name="counters_not_negative",
        ),
        CheckConstraint("NOT system_fault OR state = 'failed'", name="system_fault_only_failed"),
        # The queue: the oldest queued ticket first (7.4).
        Index("ix_tickets_queue", "queued_at", postgresql_where="state = 'queued'"),
        Index("ix_tickets_state", "state"),
    )


class TicketTransition(Base):
    """Every state change: from, to, reason, actor and time (spec section 8)."""

    __tablename__ = "ticket_transitions"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("tickets.id", ondelete="CASCADE"))
    # None for the first row, when the ticket is created in Received.
    from_state: Mapped[State | None] = mapped_column(_text_enum(State, "from_state"))
    to_state: Mapped[State] = mapped_column(_text_enum(State, "to_state"))
    queued_for: Mapped[Stage | None] = mapped_column(_text_enum(Stage, "queued_for"))
    actor: Mapped[Actor] = mapped_column(_text_enum(Actor, "actor"))
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(_Timestamp, server_default=func.now())

    ticket: Mapped[Ticket] = relationship(back_populates="transitions", lazy="raise")

    __table_args__ = (Index("ix_ticket_transitions_ticket_id", "ticket_id"),)


class TimelineEvent(Base):
    """A step on a ticket's activity timeline (7.8)."""

    __tablename__ = "timeline_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("tickets.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(50))
    visibility: Mapped[Visibility] = mapped_column(_text_enum(Visibility, "visibility"))
    message: Mapped[str] = mapped_column(Text)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(_Timestamp, server_default=func.now())

    ticket: Mapped[Ticket] = relationship(back_populates="timeline", lazy="raise")

    __table_args__ = (Index("ix_timeline_events_ticket_id", "ticket_id"),)


class ModelCall(Base):
    """One model call and its cost, written as soon as it returns (section 8, 5).

    Written by the model gateway (milestone 2). A ticket's spend is the sum of its rows.
    """

    __tablename__ = "model_calls"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("tickets.id", ondelete="CASCADE"))
    stage: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(100))
    input_tokens: Mapped[int]
    output_tokens: Mapped[int]
    cache_read_tokens: Mapped[int] = mapped_column(server_default="0")
    cache_write_tokens: Mapped[int] = mapped_column(server_default="0")
    cost_usd: Mapped[Decimal] = mapped_column(_Money)
    duration_ms: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(_Timestamp, server_default=func.now())

    __table_args__ = (Index("ix_model_calls_ticket_id", "ticket_id"),)


class AcceptanceTest(Base):
    """Each version of a ticket's acceptance test (spec 7.3, ARCHITECTURE.md 5).

    Written by the worker when a Specify run ends: the test it wrote and whether it
    failed on the original code. When Specify succeeds, that version is saved as
    **frozen** in the same transaction as the ticket's move to *Implementing*. Verify
    runs the frozen version, checking its hash, whatever is in the working copy. A
    re-specified test (7.7) becomes the new frozen version; a ticket has at most one.
    """

    __tablename__ = "acceptance_tests"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("tickets.id", ondelete="CASCADE"))
    version: Mapped[int]  # from 1, per ticket
    path: Mapped[str] = mapped_column(String(500))  # relative to the repository root
    content: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64))
    base_commit: Mapped[str] = mapped_column(String(64))  # the commit it was run against
    failed_on_original: Mapped[bool]
    frozen: Mapped[bool] = mapped_column(server_default="false")
    created_at: Mapped[datetime] = mapped_column(_Timestamp, server_default=func.now())

    __table_args__ = (
        UniqueConstraint("ticket_id", "version"),
        # Only a test that failed on the original code can be frozen (7.3).
        CheckConstraint("NOT frozen OR failed_on_original", name="frozen_failed_on_original"),
        Index(
            "uq_acceptance_tests_frozen",
            "ticket_id",
            unique=True,
            postgresql_where="frozen",
        ),
    )


class Rejection(Base):
    """A rejection comment and what became of it (7.7).

    The API records it as *waiting*, and the decision loop in the worker classifies it
    with one model call: *fix is wrong* and *misunderstood* send the ticket back (or to
    *Rejected (final)* at the limit); anything else, or a failed call, flags it for the
    owner. The owner settles a flagged one: as one of the two routes, by approving
    anyway, or by dismissing it with a message to the requester. A ticket has at most
    one rejection waiting or flagged, and while it has one, nobody else decides.

    The comment is redacted like a report (spec 9). It becomes the reason of the move
    it causes, which is how the next run receives it (PLAN.md interface A').
    """

    __tablename__ = "rejections"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("tickets.id", ondelete="CASCADE"))
    author_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    # The author's role when they rejected, and so the actor of the move it causes.
    actor: Mapped[Actor] = mapped_column(_text_enum(Actor, "actor"))
    from_state: Mapped[State] = mapped_column(_text_enum(State, "from_state"))
    comment: Mapped[str] = mapped_column(Text)
    status: Mapped[RejectionStatus] = mapped_column(
        _text_enum(RejectionStatus, "status"), server_default=RejectionStatus.WAITING.value
    )
    # The classifier's answer; None until classified, and when the call failed.
    classification: Mapped[RejectionClass | None] = mapped_column(
        _text_enum(RejectionClass, "classification")
    )
    classification_reason: Mapped[str | None] = mapped_column(Text)
    # The stage it sent the ticket back to, after any owner resolution or override.
    route: Mapped[Stage | None] = mapped_column(_text_enum(Stage, "route"))
    # The owner's note for the agent (resolved into a route) or message to the
    # requester (dismissed).
    owner_note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(_Timestamp, server_default=func.now())
    settled_at: Mapped[datetime | None] = mapped_column(_Timestamp)

    __table_args__ = (
        Index("ix_rejections_ticket_id", "ticket_id"),
        # One comment at a time per ticket: nobody decides while one is open.
        Index(
            "uq_rejections_open",
            "ticket_id",
            unique=True,
            postgresql_where="status IN ('waiting', 'flagged')",
        ),
        # The decision loop takes the oldest waiting comment.
        Index("ix_rejections_waiting", "id", postgresql_where="status = 'waiting'"),
        CheckConstraint(
            "route IS NULL OR route IN ('implement', 'specify')", name="route_is_a_rejection"
        ),
    )


class Screenshot(Base):
    """An image attached to a report. Stored as-is and shown only to the owner (spec 9).

    The bytes live in Postgres with everything else (ADR-0003); uploads are small and
    capped in size.
    """

    __tablename__ = "screenshots"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("tickets.id", ondelete="CASCADE"))
    content_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int]
    data: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    created_at: Mapped[datetime] = mapped_column(_Timestamp, server_default=func.now())

    __table_args__ = (Index("ix_screenshots_ticket_id", "ticket_id"),)


class OwnerSettings(Base):
    """Owner configuration (7.9) and the pause flag. Exactly one row, with id 1.

    Defaults are the spec's where it gives one. Attempts have no spec default; 3 is a
    starting guess. The per-ticket spend limit starts at $2 (13.3).
    """

    __tablename__ = "settings"

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, server_default="1")
    paused: Mapped[bool] = mapped_column(server_default="false")
    attempt_limit: Mapped[int] = mapped_column(server_default="3")
    rejection_limit: Mapped[int] = mapped_column(server_default="2")
    resubmission_limit: Mapped[int] = mapped_column(server_default="2")
    ticket_spend_limit_usd: Mapped[Decimal] = mapped_column(_Money, server_default="2")
    preview_expiry_hours: Mapped[int] = mapped_column(server_default="72")
    approval_mode: Mapped[ApprovalMode] = mapped_column(
        _text_enum(ApprovalMode, "approval_mode"),
        server_default=ApprovalMode.REQUESTER_CONFIRMS.value,
    )
    approval_timeout_days: Mapped[int] = mapped_column(server_default="7")
    large_change_files: Mapped[int] = mapped_column(server_default="5")
    large_change_lines: Mapped[int] = mapped_column(server_default="150")
    # How long the worker keeps trying a ticket's work that the system can't run (7.4).
    system_fault_minutes: Mapped[int] = mapped_column(server_default="10")
    updated_at: Mapped[datetime] = mapped_column(_Timestamp, server_default=func.now())

    __table_args__ = (
        CheckConstraint("id = 1", name="single_row"),
        CheckConstraint(
            "attempt_limit >= 1 AND rejection_limit >= 1 AND resubmission_limit >= 0",
            name="limits_positive",
        ),
        CheckConstraint("system_fault_minutes >= 1", name="system_fault_minutes_positive"),
    )


class ApprovedChange(Base):
    """A change that passed re-verification on the latest code (7.7), written in the
    same transaction as the ticket's move to *Approved*.

    It holds everything the pull request needs, so the API never reads the worker's
    working copy: the commit the change was rebased onto, and the change itself as a
    binary diff from it, the acceptance test included. A ticket re-verified again after
    going back to implementing gets a new row; the latest is the one that counts.
    """

    __tablename__ = "approved_changes"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("tickets.id", ondelete="CASCADE"))
    base_commit: Mapped[str] = mapped_column(String(64))
    diff: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)  # `git diff --binary`
    # Change size without the acceptance tests folder, and whether it is large (7.7).
    files_changed: Mapped[int]
    lines_changed: Mapped[int]
    large: Mapped[bool]
    summary: Mapped[str] = mapped_column(Text)  # plain language, for the pull request
    created_at: Mapped[datetime] = mapped_column(_Timestamp, server_default=func.now())

    __table_args__ = (Index("ix_approved_changes_ticket_id", "ticket_id"),)


class PullRequest(Base):
    """A ticket's pull request on the target app's repository (7.7, ADR-0010).

    At most one per ticket, enforced by the unique ticket: the row is written before
    the pull request is created on GitHub, so a crash part-way is finished, never
    repeated.
    """

    __tablename__ = "pull_requests"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ticket_id: Mapped[int] = mapped_column(
        ForeignKey("tickets.id", ondelete="CASCADE"), unique=True
    )
    approved_change_id: Mapped[int] = mapped_column(ForeignKey("approved_changes.id"))
    branch: Mapped[str] = mapped_column(String(255))
    head_commit: Mapped[str | None] = mapped_column(String(64))
    number: Mapped[int | None]
    url: Mapped[str | None] = mapped_column(Text)
    status: Mapped[PullRequestStatus] = mapped_column(
        _text_enum(PullRequestStatus, "pull_request_status")
    )
    large: Mapped[bool]
    # The owner's reason when it was closed without merging, if they gave one.
    closed_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(_Timestamp, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(_Timestamp, server_default=func.now())

    __table_args__ = (
        CheckConstraint("status = 'opening' OR number IS NOT NULL", name="opened_has_number"),
        Index("ix_pull_requests_status", "status"),
    )


class PreviewStatus(StrEnum):
    """Where a preview is (spec 7.6). *Requested* waits for the worker to start it."""

    REQUESTED = "requested"
    STARTING = "starting"
    RUNNING = "running"
    STOPPED = "stopped"
    FAILED = "failed"


# A ticket has at most one preview in these statuses at a time.
ACTIVE_PREVIEW_STATUSES = (PreviewStatus.REQUESTED, PreviewStatus.STARTING, PreviewStatus.RUNNING)


class PreviewStopReason(StrEnum):
    """Why a preview stopped (spec 7.6)."""

    EXPIRED = "expired"  # its time ran out
    LIMIT = "limit"  # the oldest, stopped to start another (at most 3 run)
    MOVED_ON = "moved_on"  # the ticket left *Preview ready* and *Expired, no response*
    SUPERSEDED = "superseded"  # the ticket has a newer verified commit
    LOST = "lost"  # its container disappeared (a restart, or removed by hand)


class Preview(Base):
    """A running copy of the app for one verified commit of a ticket (spec 7.6).

    Written by the worker's preview loop, which starts and stops the containers. The API
    only adds *Requested* rows, when someone asks to recreate a stopped preview.
    """

    __tablename__ = "previews"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("tickets.id", ondelete="CASCADE"))
    status: Mapped[PreviewStatus] = mapped_column(_text_enum(PreviewStatus, "status"))
    address: Mapped[str] = mapped_column(String(255))  # its host name
    # The verified commit it runs; None until the worker starts a requested preview.
    commit: Mapped[str | None] = mapped_column(String(64))
    container: Mapped[str | None] = mapped_column(String(255))
    # Who asked for it; None when the worker started it by itself.
    requested_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    stop_reason: Mapped[PreviewStopReason | None] = mapped_column(
        _text_enum(PreviewStopReason, "stop_reason")
    )
    # Why it failed to start, with the end of its log, for the owner only.
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(_Timestamp, server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(_Timestamp)
    ready_at: Mapped[datetime | None] = mapped_column(_Timestamp)
    expires_at: Mapped[datetime | None] = mapped_column(_Timestamp)
    stopped_at: Mapped[datetime | None] = mapped_column(_Timestamp)

    __table_args__ = (
        CheckConstraint(
            "(status = 'stopped') = (stop_reason IS NOT NULL)", name="stopped_has_reason"
        ),
        CheckConstraint(
            "status IN ('requested', 'stopped', 'failed') OR "
            "(commit IS NOT NULL AND container IS NOT NULL AND started_at IS NOT NULL)",
            name="started_has_container",
        ),
        CheckConstraint(
            "status <> 'running' OR (ready_at IS NOT NULL AND expires_at IS NOT NULL)",
            name="running_has_expiry",
        ),
        Index(
            "uq_previews_active",
            "ticket_id",
            unique=True,
            postgresql_where="status IN ('requested', 'starting', 'running')",
        ),
        Index("ix_previews_ticket_id", "ticket_id"),
    )
