"""Acceptance tests

Each version of a ticket's acceptance test, with at most one frozen per ticket
(spec 7.3, task 2.2).

Revision ID: 33f83c2ba9ac
Revises: 3117f25bdd77
Create Date: 2026-12-22 00:39:36.056855
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "33f83c2ba9ac"
down_revision: str | Sequence[str] | None = "3117f25bdd77"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "acceptance_tests",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("ticket_id", sa.BigInteger(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("path", sa.String(length=500), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("base_commit", sa.String(length=64), nullable=False),
        sa.Column("failed_on_original", sa.Boolean(), nullable=False),
        sa.Column("frozen", sa.Boolean(), server_default="false", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "NOT frozen OR failed_on_original",
            name=op.f("ck_acceptance_tests_frozen_failed_on_original"),
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["tickets.id"],
            name=op.f("fk_acceptance_tests_ticket_id_tickets"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_acceptance_tests")),
        sa.UniqueConstraint("ticket_id", "version", name=op.f("uq_acceptance_tests_ticket_id")),
    )
    op.create_index(
        "uq_acceptance_tests_frozen",
        "acceptance_tests",
        ["ticket_id"],
        unique=True,
        postgresql_where="frozen",
    )


def downgrade() -> None:
    op.drop_index(
        "uq_acceptance_tests_frozen", table_name="acceptance_tests", postgresql_where="frozen"
    )
    op.drop_table("acceptance_tests")
