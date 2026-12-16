"""core: organization_financial_settings + organization_exchange_rate_history
(financial architecture program F2, §10 taxation flag + CUR-06).

Both purely additive — no existing table or column is touched.

``organization_financial_settings``: one row per organization, lazily
created on first write (same convention as ``organization_email_settings``
— no row is the default/unconfigured state). ``taxation_enabled`` has no
server default at the column level deliberately: a row that doesn't
exist resolves to "taxation enabled" at the application layer (the
service's own default), not via a DB default on a row that was never
created — mirrors the same lazy-create convention everywhere else in
this codebase.

``organization_exchange_rate_history``: append-only, multi-row per
organization. ``rate > 0`` and ``base_currency <> secondary_currency``
are enforced as CHECK constraints — not just application validation —
so a buggy future write path can't silently corrupt the history.

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-16
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0022"
down_revision: str | None = "0021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "organization_financial_settings",
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column(
            "taxation_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"]),
        sa.PrimaryKeyConstraint("organization_id"),
    )

    op.create_table(
        "organization_exchange_rate_history",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("base_currency", sa.String(length=3), nullable=False),
        sa.Column("secondary_currency", sa.String(length=3), nullable=False),
        sa.Column("rate", sa.Numeric(18, 6), nullable=False),
        sa.Column("effective_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("set_by_user_id", sa.UUID(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("rate > 0", name="ck_exchange_rate_history_rate_positive"),
        sa.CheckConstraint(
            "base_currency <> secondary_currency",
            name="ck_exchange_rate_history_distinct_currencies",
        ),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"]),
        sa.ForeignKeyConstraint(["set_by_user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_organization_exchange_rate_history_organization_id"),
        "organization_exchange_rate_history",
        ["organization_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_organization_exchange_rate_history_organization_id"),
        table_name="organization_exchange_rate_history",
    )
    op.drop_table("organization_exchange_rate_history")
    op.drop_table("organization_financial_settings")
