"""Notify on ticket activity

A trigger on inserts into `timeline_events` and `model_calls` calls
`pg_notify('cuttlefish_ticket', <ticket id>)`, so the API can push a ticket's new
timeline events and running cost to open ticket pages (ARCHITECTURE 9, milestone 3
interface E). Postgres delivers a notification only when its transaction commits, so a
listener never hears about a row it can't read yet.

Revision ID: 6a9df6781686
Revises: 33f83c2ba9ac
Create Date: 2026-12-25 12:00:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "6a9df6781686"
down_revision: str | Sequence[str] | None = "33f83c2ba9ac"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("timeline_events", "model_calls")


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION notify_ticket() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM pg_notify('cuttlefish_ticket', NEW.ticket_id::text);
            RETURN NULL;
        END
        $$
        """
    )
    for table in TABLES:
        op.execute(
            f"CREATE TRIGGER {table}_notify_ticket AFTER INSERT ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION notify_ticket()"
        )


def downgrade() -> None:
    for table in TABLES:
        op.execute(f"DROP TRIGGER {table}_notify_ticket ON {table}")
    op.execute("DROP FUNCTION notify_ticket()")
