"""System faults

A ticket that the system couldn't run (spec 7.4) ends in *Failed* with
`tickets.system_fault` set, so the owner's list can badge it; `transition()` sets and
clears it, and a check keeps it to *Failed* tickets. `settings.system_fault_minutes` is
how long the worker keeps trying such a ticket first (7.9, default 10).

Revision ID: 3a4fbb5a4d47
Revises: 6a9df6781686
Create Date: 2026-12-26 23:45:26.641355
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "3a4fbb5a4d47"
down_revision: str | Sequence[str] | None = "6a9df6781686"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "settings",
        sa.Column("system_fault_minutes", sa.Integer(), server_default="10", nullable=False),
    )
    op.create_check_constraint(
        "system_fault_minutes_positive", "settings", "system_fault_minutes >= 1"
    )
    op.add_column(
        "tickets", sa.Column("system_fault", sa.Boolean(), server_default="false", nullable=False)
    )
    op.create_check_constraint(
        "system_fault_only_failed", "tickets", "NOT system_fault OR state = 'failed'"
    )


def downgrade() -> None:
    op.drop_constraint("system_fault_only_failed", "tickets", type_="check")
    op.drop_column("tickets", "system_fault")
    op.drop_constraint("system_fault_minutes_positive", "settings", type_="check")
    op.drop_column("settings", "system_fault_minutes")
