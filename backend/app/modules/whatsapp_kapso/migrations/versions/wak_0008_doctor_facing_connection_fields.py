"""whatsapp_kapso: doctor-facing connection fields.

Phase 7 ("fully managed WhatsApp" mandate — doctor-facing full managed
UI). Adds ``verified_business_name`` (Meta's own ``verified_name`` for
the connected number — confirmed present in Kapso's
``GET /whatsapp/phone_numbers`` response schema, 2026-12-10 investigation
— captured so the simplified connection view can show a real business
name instead of a raw phone-number id) and
``assisted_onboarding_requested_at`` (durably records that a clinic
asked to migrate an existing API-provider number, for an operator to
action per ``docs/checklists/whatsapp-existing-number-assisted-
onboarding.md`` — nothing here automates that process).

Additive only — every new column nullable, no behavior change for any
existing row.

Revision ID: wak_0008
Revises: wak_0007
Create Date: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "wak_0008"
down_revision: str | None = "wak_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "whatsapp_kapso_settings",
        sa.Column("verified_business_name", sa.String(length=200), nullable=True),
    )
    op.add_column(
        "whatsapp_kapso_settings",
        sa.Column("assisted_onboarding_requested_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("whatsapp_kapso_settings", "assisted_onboarding_requested_at")
    op.drop_column("whatsapp_kapso_settings", "verified_business_name")
