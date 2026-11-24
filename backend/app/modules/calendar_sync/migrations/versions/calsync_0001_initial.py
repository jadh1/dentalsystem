"""calendar_sync: initial schema.

Tables (own Alembic branch ``calendar_sync``, so uninstall is branch-scoped
and drops only these):
    - ``calendar_connections`` — one staff member's personal Google/
      Microsoft calendar OAuth connection, scoped (clinic_id, user_id,
      provider).
    - ``calendar_event_mappings`` — outbox queue row + audit record for
      syncing one appointment to one connection.

Revision ID: calsync_0001
Revises:
Create Date: 2026-11-24
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "calsync_0001"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = ("calendar_sync",)
# FK to appointments.id (created in ag_0001) — same pattern as
# telephony's tel_0001 depending on pat_0003 for its patients FK.
depends_on: str | Sequence[str] | None = ("ag_0001",)


def upgrade() -> None:
    op.create_table(
        "calendar_connections",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("clinic_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("provider", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("access_token_encrypted", sa.Text(), nullable=False),
        sa.Column("refresh_token_encrypted", sa.Text(), nullable=False),
        sa.Column("token_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("external_calendar_id", sa.String(length=255), nullable=True),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["clinic_id"], ["clinics.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "clinic_id", "user_id", "provider", name="uq_calendar_connection_user_provider"
        ),
    )
    op.create_index(
        "idx_calendar_connections_clinic", "calendar_connections", ["clinic_id"], unique=False
    )
    op.create_index(
        "idx_calendar_connections_user", "calendar_connections", ["user_id"], unique=False
    )

    op.create_table(
        "calendar_event_mappings",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("appointment_id", sa.UUID(), nullable=False),
        sa.Column("connection_id", sa.UUID(), nullable=False),
        sa.Column("clinic_id", sa.UUID(), nullable=False),
        sa.Column("external_event_id", sa.String(length=255), nullable=True),
        sa.Column("sync_status", sa.String(length=20), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["appointment_id"], ["appointments.id"]),
        sa.ForeignKeyConstraint(["connection_id"], ["calendar_connections.id"]),
        sa.ForeignKeyConstraint(["clinic_id"], ["clinics.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "appointment_id", "connection_id", name="uq_calendar_event_mapping_appt_connection"
        ),
    )
    op.create_index(
        "idx_calendar_event_mappings_clinic", "calendar_event_mappings", ["clinic_id"], unique=False
    )
    op.create_index(
        "idx_calendar_event_mappings_connection",
        "calendar_event_mappings",
        ["connection_id"],
        unique=False,
    )
    op.create_index(
        "idx_calendar_event_mappings_poll",
        "calendar_event_mappings",
        ["sync_status", "updated_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_table("calendar_event_mappings")
    op.drop_table("calendar_connections")
