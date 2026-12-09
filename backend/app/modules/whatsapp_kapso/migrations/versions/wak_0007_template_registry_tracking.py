"""whatsapp_kapso: template-provisioning tracking columns.

Phase 4 ("fully managed WhatsApp" mandate — authoritative multilingual
template provisioning). Extends the existing per-clinic template cache
(``whatsapp_kapso_templates``) rather than adding a second table:
``provider_template_id`` (Meta's own template id), ``rejection_reason``,
and ``registry_notification_type``/``registry_version`` (set only for a
row this phase's new provisioning mechanism actually submitted/adopted —
NULL for any organic template, e.g. ``qa_appointment_test``, that this
registry does not manage and never touches).

Also adds ``whatsapp_kapso_settings.templates_auto_provisioned_at`` — the
automatic-provisioning sweep's "already handled this clinic" marker, so a
newly-connected clinic is only ever auto-triggered once.

Additive only — every new column nullable, no behavior change for any
existing row.

Revision ID: wak_0007
Revises: wak_0006
Create Date: 2026-12-09
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "wak_0007"
down_revision: str | None = "wak_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "whatsapp_kapso_templates",
        sa.Column("provider_template_id", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "whatsapp_kapso_templates",
        sa.Column("rejection_reason", sa.Text(), nullable=True),
    )
    op.add_column(
        "whatsapp_kapso_templates",
        sa.Column("registry_notification_type", sa.String(length=100), nullable=True),
    )
    op.add_column(
        "whatsapp_kapso_templates",
        sa.Column("registry_version", sa.Integer(), nullable=True),
    )
    op.add_column(
        "whatsapp_kapso_settings",
        sa.Column("templates_auto_provisioned_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("whatsapp_kapso_settings", "templates_auto_provisioned_at")
    op.drop_column("whatsapp_kapso_templates", "registry_version")
    op.drop_column("whatsapp_kapso_templates", "registry_notification_type")
    op.drop_column("whatsapp_kapso_templates", "rejection_reason")
    op.drop_column("whatsapp_kapso_templates", "provider_template_id")
