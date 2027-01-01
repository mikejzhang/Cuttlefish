"""Rejections

Each rejection comment (spec 7.7): who wrote it and from which state, the comment
(redacted), its status, the classifier's answer and reason, the route it sent the
ticket back on, and the owner's note or message. A partial unique index keeps at most
one comment waiting or flagged per ticket.

Revision ID: 298c722af022
Revises: 3a4fbb5a4d47
Create Date: 2027-01-01 11:45:13.657328
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "298c722af022"
down_revision: str | Sequence[str] | None = "3a4fbb5a4d47"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "rejections",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("ticket_id", sa.BigInteger(), nullable=False),
        sa.Column("author_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "actor",
            sa.Enum(
                "system",
                "requester",
                "owner",
                name="actor",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            "from_state",
            sa.Enum(
                "received",
                "triaging",
                "queued",
                "specifying",
                "implementing",
                "verifying",
                "preview_ready",
                "re_verifying",
                "approved",
                "merged",
                "not_merged",
                "duplicate",
                "needs_more_info",
                "out_of_scope",
                "needs_owner",
                "failed",
                "rejected_final",
                "expired_no_response",
                "cancelled",
                name="from_state",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("comment", sa.Text(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "waiting",
                "flagged",
                "sent_back",
                "final",
                "dismissed",
                "dropped",
                name="status",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            server_default="waiting",
            nullable=False,
        ),
        sa.Column(
            "classification",
            sa.Enum(
                "fix_is_wrong",
                "misunderstood",
                "other",
                name="classification",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=True,
        ),
        sa.Column("classification_reason", sa.Text(), nullable=True),
        sa.Column(
            "route",
            sa.Enum(
                "specify",
                "implement",
                "re_verify",
                name="route",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=True,
        ),
        sa.Column("owner_note", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("settled_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "route IS NULL OR route IN ('implement', 'specify')",
            name=op.f("ck_rejections_route_is_a_rejection"),
        ),
        sa.ForeignKeyConstraint(
            ["author_id"], ["users.id"], name=op.f("fk_rejections_author_id_users")
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["tickets.id"],
            name=op.f("fk_rejections_ticket_id_tickets"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_rejections")),
    )
    op.create_index("ix_rejections_ticket_id", "rejections", ["ticket_id"], unique=False)
    op.create_index(
        "ix_rejections_waiting",
        "rejections",
        ["id"],
        unique=False,
        postgresql_where="status = 'waiting'",
    )
    op.create_index(
        "uq_rejections_open",
        "rejections",
        ["ticket_id"],
        unique=True,
        postgresql_where="status IN ('waiting', 'flagged')",
    )


def downgrade() -> None:
    op.drop_index(
        "uq_rejections_open",
        table_name="rejections",
        postgresql_where="status IN ('waiting', 'flagged')",
    )
    op.drop_index(
        "ix_rejections_waiting", table_name="rejections", postgresql_where="status = 'waiting'"
    )
    op.drop_index("ix_rejections_ticket_id", table_name="rejections")
    op.drop_table("rejections")
