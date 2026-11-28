"""Users and ticket requesters

The `users` table (task 2.8): people signed in through the target app's identity
token, with their role. Tickets record who filed them; existing tickets have none.

Revision ID: bf777f44a288
Revises: cf63af483990
Create Date: 2026-11-28 18:18:10.607240
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "bf777f44a288"
down_revision: str | Sequence[str] | None = "cf63af483990"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("external_id", sa.String(length=255), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column(
            "role",
            sa.Enum(
                "requester",
                "owner",
                name="role",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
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
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("external_id", name=op.f("uq_users_external_id")),
    )
    op.add_column("tickets", sa.Column("requester_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        op.f("fk_tickets_requester_id_users"), "tickets", "users", ["requester_id"], ["id"]
    )


def downgrade() -> None:
    op.drop_constraint(op.f("fk_tickets_requester_id_users"), "tickets", type_="foreignkey")
    op.drop_column("tickets", "requester_id")
    op.drop_table("users")
