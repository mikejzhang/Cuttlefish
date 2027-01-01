"""Approved changes and pull requests

`approved_changes`: each change that passed re-verification on the latest code, as a
binary diff from the commit it was rebased onto, with its size (7.7). `pull_requests`:
at most one per ticket, written before GitHub is asked, so a crash never opens two
(task 4.7).

Revision ID: 51715d349250
Revises: 3a4fbb5a4d47
Create Date: 2027-01-01 11:35:34.372308
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "51715d349250"
down_revision: str | Sequence[str] | None = "3a4fbb5a4d47"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "approved_changes",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("ticket_id", sa.BigInteger(), nullable=False),
        sa.Column("base_commit", sa.String(length=64), nullable=False),
        sa.Column("diff", sa.LargeBinary(), nullable=False),
        sa.Column("files_changed", sa.Integer(), nullable=False),
        sa.Column("lines_changed", sa.Integer(), nullable=False),
        sa.Column("large", sa.Boolean(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["tickets.id"],
            name=op.f("fk_approved_changes_ticket_id_tickets"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_approved_changes")),
    )
    op.create_index(
        "ix_approved_changes_ticket_id", "approved_changes", ["ticket_id"], unique=False
    )
    op.create_table(
        "pull_requests",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("ticket_id", sa.BigInteger(), nullable=False),
        sa.Column("approved_change_id", sa.BigInteger(), nullable=False),
        sa.Column("branch", sa.String(length=255), nullable=False),
        sa.Column("head_commit", sa.String(length=64), nullable=True),
        sa.Column("number", sa.Integer(), nullable=True),
        sa.Column("url", sa.Text(), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "opening",
                "open",
                "merged",
                "closed",
                name="pull_request_status",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("large", sa.Boolean(), nullable=False),
        sa.Column("closed_reason", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status = 'opening' OR number IS NOT NULL",
            name=op.f("ck_pull_requests_opened_has_number"),
        ),
        sa.ForeignKeyConstraint(
            ["approved_change_id"],
            ["approved_changes.id"],
            name=op.f("fk_pull_requests_approved_change_id_approved_changes"),
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["tickets.id"],
            name=op.f("fk_pull_requests_ticket_id_tickets"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_pull_requests")),
        sa.UniqueConstraint("ticket_id", name=op.f("uq_pull_requests_ticket_id")),
    )
    op.create_index("ix_pull_requests_status", "pull_requests", ["status"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_pull_requests_status", table_name="pull_requests")
    op.drop_table("pull_requests")
    op.drop_index("ix_approved_changes_ticket_id", table_name="approved_changes")
    op.drop_table("approved_changes")
