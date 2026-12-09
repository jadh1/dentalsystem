"""whatsapp_kapso: track the setup link behind a pending onboarding.

Phase 3 ("fully managed WhatsApp" mandate — customer onboarding lifecycle).
Adds ``connection_type`` (audit of which of Kapso's two documented setup-
link connection types, 'dedicated' | 'coexistence', the clinic requested),
``setup_link_id``, and ``setup_link_expires_at`` to ``whatsapp_kapso_settings``
so the new reconciliation job (``KapsoService.reconcile_pending_onboarding``)
can poll Kapso's own ``GET .../setup_links`` for a session that never
reported back via webhook — the exact pattern Kapso's own docs recommend.

Additive only — every new column nullable, no behavior change for any row
that doesn't opt in.

Revision ID: wak_0006
Revises: wak_0005
Create Date: 2026-12-09
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "wak_0006"
down_revision: str | None = "wak_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "whatsapp_kapso_settings",
        sa.Column("connection_type", sa.String(length=20), nullable=True),
    )
    op.add_column(
        "whatsapp_kapso_settings",
        sa.Column("setup_link_id", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "whatsapp_kapso_settings",
        sa.Column("setup_link_expires_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("whatsapp_kapso_settings", "setup_link_expires_at")
    op.drop_column("whatsapp_kapso_settings", "setup_link_id")
    op.drop_column("whatsapp_kapso_settings", "connection_type")
