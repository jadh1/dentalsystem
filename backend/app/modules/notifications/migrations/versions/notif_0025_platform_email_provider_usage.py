"""notifications: platform-wide email provider usage cache (GitHub #38, DF-37).

New singleton table (one row, ``id=1``, enforced at the application
layer) caching the sending email provider's own real, account-wide
usage/rate-limit figures — captured opportunistically from Resend's
documented response headers (``x-resend-daily-quota``/
``x-resend-monthly-quota``/``ratelimit-*``) on every send, since this
deployment shares exactly one ``RESEND_API_KEY`` across every clinic.
Replaces the previously-dead ``EmailUsageSummary.provider_reported``
field in ``usage.py``, which was unconditionally ``None``.

Revision ID: notif_0025
Revises: notif_0024
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "notif_0025"
down_revision: str | None = "notif_0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "platform_email_provider_usage",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("provider", sa.String(length=20), nullable=False),
        sa.Column("daily_quota", sa.Integer(), nullable=True),
        sa.Column("monthly_quota", sa.Integer(), nullable=True),
        sa.Column("rate_limit_limit", sa.Integer(), nullable=True),
        sa.Column("rate_limit_remaining", sa.Integer(), nullable=True),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )


def downgrade() -> None:
    op.drop_table("platform_email_provider_usage")
