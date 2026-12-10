"""whatsapp_kapso: organization-level WhatsApp quota (platform
administration foundation, Stage 3, 2026-12-10).

Adds ``whatsapp_kapso_organization_quotas`` — one row per organization,
created lazily on first send attempt (mirrors ``copilot_settings``'s own
lazy-create shape), never backfilled by this migration since an
organization that has never sent a centrally-managed WhatsApp message
needs no row at all. Purely additive — no existing table/column changes.

Revision ID: wak_0010
Revises: wak_0009
Create Date: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "wak_0010"
down_revision: str | None = "wak_0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "whatsapp_kapso_organization_quotas",
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("monthly_allowance_override", sa.Integer(), nullable=True),
        sa.Column("is_unlimited", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column(
            "bonus_allowance_this_period",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column(
            "centrally_managed_messages_used",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "self_managed_messages_used",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("organization_id"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"]),
    )


def downgrade() -> None:
    op.drop_table("whatsapp_kapso_organization_quotas")
