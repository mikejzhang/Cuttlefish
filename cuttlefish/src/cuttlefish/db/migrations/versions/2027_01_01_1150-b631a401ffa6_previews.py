"""Previews

One row per preview of a ticket's verified commit (spec 7.6): its address, container,
status, when it became ready and expires, and why it stopped. A partial unique index
keeps one active preview (requested, starting or running) per ticket.

Revision ID: b631a401ffa6
Revises: 298c722af022
Create Date: 2027-01-01 11:50:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b631a401ffa6"
down_revision: str | Sequence[str] | None = "298c722af022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "previews",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("ticket_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "requested",
                "starting",
                "running",
                "stopped",
                "failed",
                name="status",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("address", sa.String(length=255), nullable=False),
        sa.Column("commit", sa.String(length=64), nullable=True),
        sa.Column("container", sa.String(length=255), nullable=True),
        sa.Column("requested_by_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "stop_reason",
            sa.Enum(
                "expired",
                "limit",
                "moved_on",
                "superseded",
                "lost",
                name="stop_reason",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=True,
        ),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ready_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("stopped_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(status = 'stopped') = (stop_reason IS NOT NULL)",
            name=op.f("ck_previews_stopped_has_reason"),
        ),
        sa.CheckConstraint(
            "status <> 'running' OR (ready_at IS NOT NULL AND expires_at IS NOT NULL)",
            name=op.f("ck_previews_running_has_expiry"),
        ),
        sa.CheckConstraint(
            "status IN ('requested', 'stopped', 'failed') OR "
            "(commit IS NOT NULL AND container IS NOT NULL AND started_at IS NOT NULL)",
            name=op.f("ck_previews_started_has_container"),
        ),
        sa.ForeignKeyConstraint(
            ["requested_by_id"], ["users.id"], name=op.f("fk_previews_requested_by_id_users")
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["tickets.id"],
            name=op.f("fk_previews_ticket_id_tickets"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_previews")),
    )
    op.create_index("ix_previews_ticket_id", "previews", ["ticket_id"], unique=False)
    op.create_index(
        "uq_previews_active",
        "previews",
        ["ticket_id"],
        unique=True,
        postgresql_where="status IN ('requested', 'starting', 'running')",
    )


def downgrade() -> None:
    op.drop_index(
        "uq_previews_active",
        table_name="previews",
        postgresql_where="status IN ('requested', 'starting', 'running')",
    )
    op.drop_index("ix_previews_ticket_id", table_name="previews")
    op.drop_table("previews")
