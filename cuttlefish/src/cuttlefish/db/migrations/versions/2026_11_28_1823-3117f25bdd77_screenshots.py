"""Screenshots

Images attached to reports (task 2.9), stored as-is and shown only to the owner
(spec 9).

Revision ID: 3117f25bdd77
Revises: bf777f44a288
Create Date: 2026-11-28 18:23:02.165501
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "3117f25bdd77"
down_revision: str | Sequence[str] | None = "bf777f44a288"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "screenshots",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("ticket_id", sa.BigInteger(), nullable=False),
        sa.Column("content_type", sa.String(length=100), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("data", sa.LargeBinary(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["tickets.id"],
            name=op.f("fk_screenshots_ticket_id_tickets"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_screenshots")),
    )
    op.create_index("ix_screenshots_ticket_id", "screenshots", ["ticket_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_screenshots_ticket_id", table_name="screenshots")
    op.drop_table("screenshots")
