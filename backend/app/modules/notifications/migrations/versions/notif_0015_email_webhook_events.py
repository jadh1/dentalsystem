"""notifications: email_webhook_events table (SUB-A task 2).

Durable, idempotent log of every Resend webhook event received, unique
on (provider, event_id). ``applied``/``pending_reason``/``applied_at``
split "recorded" from "successfully applied" — the durability
correction (see EmailWebhookEvent's own docstring in models.py).

Revision ID: notif_0015
Revises: notif_0014
Create Date: 2026-12-11
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "notif_0015"
down_revision: str | None = "notif_0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "email_webhook_events",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("provider", sa.String(length=50), nullable=False),
        sa.Column("event_id", sa.String(length=255), nullable=False),
        sa.Column("event_type", sa.String(length=100), nullable=False),
        sa.Column(
            "received_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("applied", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("pending_reason", sa.String(length=100), nullable=True),
        sa.Column("applied_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("raw_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_unique_constraint(
        "uq_email_webhook_events_provider_event_id",
        "email_webhook_events",
        ["provider", "event_id"],
    )


def downgrade() -> None:
    op.drop_table("email_webhook_events")
