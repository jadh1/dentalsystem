"""whatsapp_kapso module — shared Dentisflow-owned WhatsApp sender (GitHub #389).

Adds the three new tables needed to represent a platform-owned WhatsApp
number (belonging to no clinic), a clinic's contractual participation in
it, and the staged-then-attributed inbound pipeline a shared number needs
(clinic unknown until resolved, unlike the existing per-clinic inbound
table). See each model's own docstring in ``models.py`` for the full
design rationale — this migration only creates the schema; nothing here
activates shared-sender messaging (``WhatsappKapsoPlatformNumber
.is_enabled`` defaults false, and no row is inserted by this migration).

``whatsapp_kapso_inbound_events``'s own ``resolved_patient_id`` is a real FK
into ``patients.id`` -- ``patients`` is its own module (already in this
module's ``manifest.depends``), so ``depends_on`` is required (caught by
``test_migration_depends_on.py``, CI repair 2026-12-24).

Revision ID: wak_0012
Revises: wak_0011
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "wak_0012"
down_revision: str | None = "wak_0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = ("pat_0001",)


def upgrade() -> None:
    op.create_table(
        "whatsapp_kapso_platform_numbers",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("phone_number_id", sa.String(64), nullable=False),
        sa.Column("business_account_id", sa.String(64), nullable=True),
        sa.Column("display_phone_number", sa.String(32), nullable=True),
        sa.Column("kapso_customer_id", sa.String(64), nullable=True),
        sa.Column("webhook_secret_encrypted", sa.Text(), nullable=False),
        sa.Column("webhook_id", sa.String(128), nullable=True),
        sa.Column("webhook_kind", sa.String(10), nullable=False, server_default="kapso"),
        sa.Column("purpose", sa.String(20), nullable=False),
        sa.Column(
            "connection_status",
            sa.String(20),
            nullable=False,
            server_default="unconfigured",
        ),
        sa.Column("is_enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("disabled_reason", sa.Text(), nullable=True),
        sa.Column("disabled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("disabled_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("daily_message_limit", sa.Integer(), nullable=False, server_default="1000"),
        sa.Column("daily_message_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("daily_count_date", sa.Date(), nullable=True),
        sa.Column("quality_rating", sa.String(20), nullable=True),
        sa.Column("quality_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
            onupdate=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(["disabled_by_user_id"], ["users.id"]),
        sa.CheckConstraint(
            "purpose IN ('qa', 'production_shared')",
            name="ck_whatsapp_kapso_platform_numbers_purpose",
        ),
        sa.CheckConstraint(
            "webhook_kind IN ('kapso', 'meta')",
            name="ck_whatsapp_kapso_platform_numbers_webhook_kind",
        ),
    )
    op.create_index(
        "uq_whatsapp_kapso_platform_numbers_phone_number_id",
        "whatsapp_kapso_platform_numbers",
        ["phone_number_id"],
        unique=True,
    )

    op.create_table(
        "whatsapp_shared_sender_participations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("clinic_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("platform_number_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "contractually_authorized",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("authorized_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("authorized_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("disclosure_name", sa.String(200), nullable=True),
        sa.Column("migrated_to_dedicated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
            onupdate=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(["clinic_id"], ["clinics.id"]),
        sa.ForeignKeyConstraint(["platform_number_id"], ["whatsapp_kapso_platform_numbers.id"]),
        sa.ForeignKeyConstraint(["authorized_by_user_id"], ["users.id"]),
        sa.UniqueConstraint("clinic_id", name="uq_whatsapp_shared_sender_participations_clinic"),
    )
    op.create_index(
        "idx_whatsapp_shared_sender_participations_clinic",
        "whatsapp_shared_sender_participations",
        ["clinic_id"],
    )
    op.create_index(
        "idx_whatsapp_shared_sender_participations_platform_number",
        "whatsapp_shared_sender_participations",
        ["platform_number_id"],
    )

    op.create_table(
        "whatsapp_shared_sender_inbound_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("platform_number_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("raw_body", sa.LargeBinary(), nullable=False),
        sa.Column("headers", postgresql.JSONB(), nullable=False),
        sa.Column("from_address", sa.String(32), nullable=True),
        sa.Column("context_id", sa.String(128), nullable=True),
        sa.Column("resolved_clinic_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("resolved_patient_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("resolution_method", sa.String(20), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("quarantine_reason", sa.Text(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="5"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
            onupdate=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(["platform_number_id"], ["whatsapp_kapso_platform_numbers.id"]),
        sa.ForeignKeyConstraint(["resolved_clinic_id"], ["clinics.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["resolved_patient_id"], ["patients.id"], ondelete="SET NULL"),
        sa.CheckConstraint(
            "status IN ('pending', 'processing', 'done', 'quarantined', 'failed')",
            name="ck_whatsapp_shared_sender_inbound_events_status",
        ),
    )
    op.create_index(
        "idx_whatsapp_shared_sender_inbound_events_platform_number",
        "whatsapp_shared_sender_inbound_events",
        ["platform_number_id"],
    )
    op.create_index(
        "idx_whatsapp_shared_sender_inbound_events_poll",
        "whatsapp_shared_sender_inbound_events",
        ["status", "received_at"],
        postgresql_where=sa.text("status IN ('pending', 'failed')"),
    )
    op.create_index(
        "ix_whatsapp_shared_sender_inbound_events_resolved_clinic_id",
        "whatsapp_shared_sender_inbound_events",
        ["resolved_clinic_id"],
    )


def downgrade() -> None:
    op.drop_table("whatsapp_shared_sender_inbound_events")
    op.drop_table("whatsapp_shared_sender_participations")
    op.drop_table("whatsapp_kapso_platform_numbers")
