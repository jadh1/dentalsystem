"""copilot module — live OpenRouter key usage/remaining-limit cache.

Adds columns to cache the last-known result of a live call to
OpenRouter's own ``/key`` endpoint (``provider_usage.fetch_key_info``):
usage, the key's own spending limit (never the account's total credit
balance), remaining, whether the key is unlimited, the last *successful*
sync time, and the last sync error (if any). Distinct from the existing
``period_*`` columns, which are Dentisflow's own self-tracked estimate
from ``agent_audit_logs`` and are untouched by this migration.

Revision ID: cop_0007
Revises: cop_0006
Create Date: 2026-11-24
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "cop_0007"
down_revision: str | None = "cop_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("copilot_settings", sa.Column("provider_usage_usd", sa.Float(), nullable=True))
    op.add_column(
        "copilot_settings", sa.Column("provider_usage_limit_usd", sa.Float(), nullable=True)
    )
    op.add_column(
        "copilot_settings",
        sa.Column("provider_usage_limit_remaining_usd", sa.Float(), nullable=True),
    )
    op.add_column(
        "copilot_settings",
        sa.Column("provider_usage_is_unlimited", sa.Boolean(), nullable=True),
    )
    op.add_column(
        "copilot_settings",
        sa.Column("provider_usage_synced_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "copilot_settings", sa.Column("provider_usage_sync_error", sa.Text(), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("copilot_settings", "provider_usage_sync_error")
    op.drop_column("copilot_settings", "provider_usage_synced_at")
    op.drop_column("copilot_settings", "provider_usage_is_unlimited")
    op.drop_column("copilot_settings", "provider_usage_limit_remaining_usd")
    op.drop_column("copilot_settings", "provider_usage_limit_usd")
    op.drop_column("copilot_settings", "provider_usage_usd")
