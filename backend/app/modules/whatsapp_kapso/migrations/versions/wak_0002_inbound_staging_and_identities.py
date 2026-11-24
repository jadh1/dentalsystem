"""whatsapp_kapso: durable inbound staging + external identity mapping.

Tables:
    - ``whatsapp_kapso_inbound_events`` — durable "inbox" row for every
      signature-verified webhook delivery, staged before any interpretation
      logic runs. A scheduler job (not yet load-bearing — see module
      CHANGELOG) drains ``pending``/``failed`` rows with per-row isolation,
      mirroring ``notifications``' ``dispatch_outbox`` poller.
    - ``whatsapp_contact_identities`` — a contact can accumulate independent
      identifiers over time (phone number, Business-Scoped User ID,
      username) per Kapso's own identity-reconciliation event. A dedicated
      table with one partial-unique index per identifier type (scoped to
      clinic) lets all three resolve to one patient without ever merging
      two different patients who happen to share one identifier.

Both tables are additive — this migration changes no existing table and no
existing behavior.

Revision ID: wak_0002
Revises: wak_0001
Create Date: 2026-11-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "wak_0002"
down_revision: str | None = "wak_0001"
branch_labels: str | Sequence[str] | None = None
# FK to patients.id (whatsapp_contact_identities.patient_id) — same
# pattern as telephony's tel_0001 depending on pat_0003 for its own
# patients FK.
depends_on: str | Sequence[str] | None = ("pat_0003",)


def upgrade() -> None:
    op.create_table(
        "whatsapp_kapso_inbound_events",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("clinic_id", sa.UUID(), nullable=False),
        # Exact bytes the signature was verified against — never re-derive
        # from a parsed/re-serialized copy.
        sa.Column("raw_body", sa.LargeBinary(), nullable=False),
        # Captures X-Idempotency-Key / X-Webhook-Batch / X-Batch-Size for
        # the processor, without widening the table for header-specific
        # columns a header shape may never need.
        sa.Column("headers", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="5"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "received_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["clinic_id"], ["clinics.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_whatsapp_kapso_inbound_events_clinic",
        "whatsapp_kapso_inbound_events",
        ["clinic_id"],
    )
    # The poller's exact query shape: due rows only, oldest first.
    op.create_index(
        "idx_whatsapp_kapso_inbound_events_poll",
        "whatsapp_kapso_inbound_events",
        ["status", "received_at"],
        postgresql_where=sa.text("status IN ('pending', 'failed')"),
    )

    op.create_table(
        "whatsapp_contact_identities",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("clinic_id", sa.UUID(), nullable=False),
        # Nullable — unlinked until matched, exactly mirroring today's
        # phone-based "recorded with patient_id=None" behavior. Never
        # auto-merged: a row only gains a patient_id through an explicit,
        # separate linking action.
        sa.Column("patient_id", sa.UUID(), nullable=True),
        sa.Column("phone_number", sa.String(length=32), nullable=True),
        sa.Column("business_scoped_user_id", sa.String(length=128), nullable=True),
        sa.Column("username", sa.String(length=128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["clinic_id"], ["clinics.id"]),
        sa.ForeignKeyConstraint(["patient_id"], ["patients.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_whatsapp_contact_identities_clinic",
        "whatsapp_contact_identities",
        ["clinic_id"],
    )
    op.create_index(
        "idx_whatsapp_contact_identities_patient",
        "whatsapp_contact_identities",
        ["patient_id"],
    )
    # One identity row per (clinic, identifier) when that identifier is
    # present — the three identifier types never collide with each other,
    # and one patient_id may legitimately be referenced by several rows
    # (phone changed, BSUID issued later, etc.).
    op.create_index(
        "uq_whatsapp_contact_identities_phone",
        "whatsapp_contact_identities",
        ["clinic_id", "phone_number"],
        unique=True,
        postgresql_where=sa.text("phone_number IS NOT NULL"),
    )
    op.create_index(
        "uq_whatsapp_contact_identities_bsuid",
        "whatsapp_contact_identities",
        ["clinic_id", "business_scoped_user_id"],
        unique=True,
        postgresql_where=sa.text("business_scoped_user_id IS NOT NULL"),
    )
    op.create_index(
        "uq_whatsapp_contact_identities_username",
        "whatsapp_contact_identities",
        ["clinic_id", "username"],
        unique=True,
        postgresql_where=sa.text("username IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_table("whatsapp_contact_identities")
    op.drop_table("whatsapp_kapso_inbound_events")
