"""Empty baseline

The starting point every later migration builds on. The first tables come with
task 1.5.

Revision ID: 242e13445f66
Revises:
Create Date: 2026-11-14 03:28:01.694578
"""

from collections.abc import Sequence

revision: str = "242e13445f66"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
