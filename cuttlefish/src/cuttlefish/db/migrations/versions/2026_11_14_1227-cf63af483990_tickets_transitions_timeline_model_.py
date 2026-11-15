"""Tickets, transitions, timeline, model calls and settings

The first real schema (task 1.5). Enums are text columns with CHECK constraints, so
adding a state later is a constraint change. Creates the single settings row.

Revision ID: cf63af483990
Revises: 242e13445f66
Create Date: 2026-11-14 12:27:12.873781
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "cf63af483990"
down_revision: str | Sequence[str] | None = "242e13445f66"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "settings",
        sa.Column("id", sa.SmallInteger(), server_default="1", nullable=False),
        sa.Column("paused", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("attempt_limit", sa.Integer(), server_default="3", nullable=False),
        sa.Column("rejection_limit", sa.Integer(), server_default="2", nullable=False),
        sa.Column("resubmission_limit", sa.Integer(), server_default="2", nullable=False),
        sa.Column(
            "ticket_spend_limit_usd",
            sa.Numeric(precision=12, scale=6),
            server_default="2",
            nullable=False,
        ),
        sa.Column("preview_expiry_hours", sa.Integer(), server_default="72", nullable=False),
        sa.Column(
            "approval_mode",
            sa.Enum(
                "requester_confirms",
                "owner_alone",
                "either",
                name="approval_mode",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            server_default="requester_confirms",
            nullable=False,
        ),
        sa.Column("approval_timeout_days", sa.Integer(), server_default="7", nullable=False),
        sa.Column("large_change_files", sa.Integer(), server_default="5", nullable=False),
        sa.Column("large_change_lines", sa.Integer(), server_default="150", nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "attempt_limit >= 1 AND rejection_limit >= 1 AND resubmission_limit >= 0",
            name=op.f("ck_settings_limits_positive"),
        ),
        sa.CheckConstraint("id = 1", name=op.f("ck_settings_single_row")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_settings")),
    )
    op.create_table(
        "tickets",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("request_type", sa.String(length=50), nullable=False),
        sa.Column("request_type_version", sa.Integer(), nullable=False),
        sa.Column("intake", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "state",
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
                name="state",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            "queued_for",
            sa.Enum(
                "specify",
                "implement",
                "re_verify",
                name="queued_for",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=True,
        ),
        sa.Column("queued_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("triage_reason", sa.Text(), nullable=True),
        sa.Column("duplicate_of_id", sa.BigInteger(), nullable=True),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("rejections", sa.Integer(), server_default="0", nullable=False),
        sa.Column("resubmissions", sa.Integer(), server_default="0", nullable=False),
        sa.Column("spend_limit_usd", sa.Numeric(precision=12, scale=6), nullable=False),
        sa.Column("base_commit", sa.String(length=64), nullable=True),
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
            "(state = 'queued') = (queued_for IS NOT NULL AND queued_at IS NOT NULL)",
            name=op.f("ck_tickets_queued_has_stage"),
        ),
        sa.CheckConstraint(
            "attempts >= 0 AND rejections >= 0 AND resubmissions >= 0",
            name=op.f("ck_tickets_counters_not_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["duplicate_of_id"], ["tickets.id"], name=op.f("fk_tickets_duplicate_of_id_tickets")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tickets")),
    )
    op.create_index(
        "ix_tickets_queue",
        "tickets",
        ["queued_at"],
        unique=False,
        postgresql_where="state = 'queued'",
    )
    op.create_index("ix_tickets_state", "tickets", ["state"], unique=False)
    op.create_table(
        "model_calls",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("ticket_id", sa.BigInteger(), nullable=False),
        sa.Column("stage", sa.String(length=32), nullable=False),
        sa.Column("model", sa.String(length=100), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("cache_read_tokens", sa.Integer(), server_default="0", nullable=False),
        sa.Column("cache_write_tokens", sa.Integer(), server_default="0", nullable=False),
        sa.Column("cost_usd", sa.Numeric(precision=12, scale=6), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["tickets.id"],
            name=op.f("fk_model_calls_ticket_id_tickets"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_model_calls")),
    )
    op.create_index("ix_model_calls_ticket_id", "model_calls", ["ticket_id"], unique=False)
    op.create_table(
        "ticket_transitions",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("ticket_id", sa.BigInteger(), nullable=False),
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
            nullable=True,
        ),
        sa.Column(
            "to_state",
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
                name="to_state",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            "queued_for",
            sa.Enum(
                "specify",
                "implement",
                "re_verify",
                name="queued_for",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=True,
        ),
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
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["tickets.id"],
            name=op.f("fk_ticket_transitions_ticket_id_tickets"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ticket_transitions")),
    )
    op.create_index(
        "ix_ticket_transitions_ticket_id", "ticket_transitions", ["ticket_id"], unique=False
    )
    op.create_table(
        "timeline_events",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("ticket_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(length=50), nullable=False),
        sa.Column(
            "visibility",
            sa.Enum(
                "requester",
                "owner",
                name="visibility",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column(
            "data", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["tickets.id"],
            name=op.f("fk_timeline_events_ticket_id_tickets"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_timeline_events")),
    )
    op.create_index("ix_timeline_events_ticket_id", "timeline_events", ["ticket_id"], unique=False)

    # The single settings row, with the defaults above.
    op.execute("INSERT INTO settings DEFAULT VALUES")


def downgrade() -> None:
    op.drop_index("ix_timeline_events_ticket_id", table_name="timeline_events")
    op.drop_table("timeline_events")
    op.drop_index("ix_ticket_transitions_ticket_id", table_name="ticket_transitions")
    op.drop_table("ticket_transitions")
    op.drop_index("ix_model_calls_ticket_id", table_name="model_calls")
    op.drop_table("model_calls")
    op.drop_index("ix_tickets_state", table_name="tickets")
    op.drop_index("ix_tickets_queue", table_name="tickets", postgresql_where="state = 'queued'")
    op.drop_table("tickets")
    op.drop_table("settings")
