"""notifications: organization-level email configuration hierarchy
(SUB-J task 1).

Two tables, structurally separated: ``organization_email_settings``
(org-editable identity/SMTP-override policy) and
``organization_email_quotas`` (platform-controlled entitlement, reachable
only via platform-scoped endpoints — see Task 5). Purely additive, no
existing table/column changes, no backfill — neither table has a row for
an organization that has never touched this feature.

Revision ID: notif_0018
Revises: notif_0017
Create Date: 2026-12-11
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "notif_0018"
down_revision: str | None = "notif_0017"
branch_labels: str | Sequence[str] | None = None
# The notifications branch's own down_revision chain predates core's
# organizations table (0011) and never threads through it, so a fresh
# `alembic upgrade heads` has no ordering constraint between the two
# branches. Both FKs below point at `organizations.id` — without this,
# alembic's topological sort is free to apply this revision before 0011
# creates the table, raising UndefinedTableError on an empty database.
depends_on: str | Sequence[str] | None = "0011"


def upgrade() -> None:
    op.create_table(
        "organization_email_settings",
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("from_name", sa.String(length=200), nullable=True),
        sa.Column("from_email", sa.String(length=255), nullable=True),
        sa.Column("reply_to", sa.String(length=255), nullable=True),
        sa.Column("smtp_provider", sa.String(length=50), nullable=True),
        sa.Column("smtp_host", sa.String(length=255), nullable=True),
        sa.Column("smtp_port", sa.Integer(), nullable=False, server_default=sa.text("587")),
        sa.Column("smtp_username", sa.String(length=255), nullable=True),
        sa.Column("smtp_password_encrypted", sa.Text(), nullable=True),
        sa.Column("smtp_use_tls", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("smtp_use_ssl", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column(
            "allow_clinic_smtp_override",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column("active_domain_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("organization_id"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"]),
    )

    op.create_table(
        "organization_email_quotas",
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("monthly_allowance_override", sa.Integer(), nullable=True),
        sa.Column("is_unlimited", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column(
            "bonus_allowance_this_period",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "custom_domains_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("max_domains", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column(
            "emails_sent_this_period",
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
    op.drop_table("organization_email_quotas")
    op.drop_table("organization_email_settings")
