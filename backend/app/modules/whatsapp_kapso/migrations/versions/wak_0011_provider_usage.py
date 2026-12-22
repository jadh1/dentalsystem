"""whatsapp_kapso module — Kapso-reported WABA usage reconciliation cache.

Adds columns to cache the last-known result of a live call to Kapso's
own ``GET /platform/v1/whatsapp/accounts/{waba_id}/usage`` endpoint
(``client.get_waba_usage``), confirmed against Kapso's published API
reference (2026-12-22, GitHub #38): billable messages and the real
Meta-billed charge for the clinic's own WABA over a time window,
distinct from this module's own locally-incremented
``WhatsappOrganizationQuota.centrally_managed_messages_used`` counter
(which only ever reflects sends this deployment itself issued, with no
visibility into whether Kapso/Meta's own billing agrees). Only ever
populated for a centrally-managed clinic with a known
``business_account_id`` — see ``service.KapsoProviderUsageService``'s
own docstring for why a self-managed clinic's own Kapso project is not
reachable with the central platform key this reconciliation uses.

Revision ID: wak_0011
Revises: wak_0010
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "wak_0011"
down_revision: str | None = "wak_0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "whatsapp_kapso_settings",
        sa.Column("provider_usage_billable_messages", sa.Integer(), nullable=True),
    )
    op.add_column(
        "whatsapp_kapso_settings",
        sa.Column("provider_usage_charge_micro_usd", sa.BigInteger(), nullable=True),
    )
    op.add_column(
        "whatsapp_kapso_settings",
        sa.Column("provider_usage_period_start", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "whatsapp_kapso_settings",
        sa.Column("provider_usage_period_end", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "whatsapp_kapso_settings",
        sa.Column("provider_usage_synced_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "whatsapp_kapso_settings",
        sa.Column("provider_usage_sync_error", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("whatsapp_kapso_settings", "provider_usage_sync_error")
    op.drop_column("whatsapp_kapso_settings", "provider_usage_synced_at")
    op.drop_column("whatsapp_kapso_settings", "provider_usage_period_end")
    op.drop_column("whatsapp_kapso_settings", "provider_usage_period_start")
    op.drop_column("whatsapp_kapso_settings", "provider_usage_charge_micro_usd")
    op.drop_column("whatsapp_kapso_settings", "provider_usage_billable_messages")
