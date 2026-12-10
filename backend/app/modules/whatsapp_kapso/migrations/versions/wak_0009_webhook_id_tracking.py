"""whatsapp_kapso: track each clinic's Kapso webhook registration id.

Platform administration foundation, Stage 1 (per-clinic webhook secret
isolation, 2026-12-10). Adds ``webhook_id`` — Kapso's own id for a
clinic's number-scoped message-webhook registration, needed by the
PATCH-based rotation endpoint (confirmed: Kapso's update-webhook API
requires both ``phone_number_id`` and ``webhook_id`` as path parameters)
and used as the idempotency signal that a number already has a webhook
registered, so a duplicate/retried ``phone_number.created`` completion
event never re-registers (and never regenerates a secret for) a number
that already has one.

Additive only — nullable, no behavior change for any existing row.

Revision ID: wak_0009
Revises: wak_0008
Create Date: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "wak_0009"
down_revision: str | None = "wak_0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "whatsapp_kapso_settings",
        sa.Column("webhook_id", sa.String(length=128), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("whatsapp_kapso_settings", "webhook_id")
