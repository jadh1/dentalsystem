"""whatsapp_kapso: central-onboarding platform event staging.

``whatsapp_kapso_platform_events`` — durable "inbox" row for every
signature-verified delivery on the new project-level platform webhook
(``whatsapp.phone_number.created`` / ``.disconnected`` / ``.reconnected`` /
``account.disabled`` / ``.restricted`` / ``.reinstated`` / ``.violation``).
Mirrors ``whatsapp_kapso_inbound_events``'s staged-then-processed shape, but
``clinic_id`` is nullable here: a platform event arrives keyed by Kapso's own
``customer.id``, and resolving that to a clinic happens during processing,
not at staging time — an event for an unrecognized customer still needs to
be durably recorded (for operator reconciliation), not silently dropped.
Idempotent on Kapso's own event id (``kapso_event_id``), since these are
occasional lifecycle events, not high-volume message traffic, and Kapso's
own id is already a stable, provider-supplied idempotency key.

Additive only — changes no existing table or behavior.

Revision ID: wak_0004
Revises: wak_0003
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "wak_0004"
down_revision: str | None = "wak_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "whatsapp_kapso_platform_events",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("kapso_event_id", sa.String(length=128), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("clinic_id", sa.UUID(), nullable=True),
        sa.Column("raw_body", sa.LargeBinary(), nullable=False),
        sa.Column("headers", postgresql.JSONB(), nullable=False),
        sa.Column(
            "status", sa.String(length=20), nullable=False, server_default="pending"
        ),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="5"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["clinic_id"], ["clinics.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_whatsapp_kapso_platform_events_event_id",
        "whatsapp_kapso_platform_events",
        ["kapso_event_id"],
        unique=True,
    )
    op.create_index(
        "idx_whatsapp_kapso_platform_events_clinic",
        "whatsapp_kapso_platform_events",
        ["clinic_id"],
    )
    op.create_index(
        "idx_whatsapp_kapso_platform_events_poll",
        "whatsapp_kapso_platform_events",
        ["status", "received_at"],
        postgresql_where=sa.text("status IN ('pending', 'failed')"),
    )


def downgrade() -> None:
    op.drop_index(
        "idx_whatsapp_kapso_platform_events_poll",
        table_name="whatsapp_kapso_platform_events",
    )
    op.drop_index(
        "idx_whatsapp_kapso_platform_events_clinic",
        table_name="whatsapp_kapso_platform_events",
    )
    op.drop_index(
        "uq_whatsapp_kapso_platform_events_event_id",
        table_name="whatsapp_kapso_platform_events",
    )
    op.drop_table("whatsapp_kapso_platform_events")
