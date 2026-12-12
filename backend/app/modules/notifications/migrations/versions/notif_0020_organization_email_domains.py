"""notifications: organization email domain verification (SUB-K task 1).

``organization_email_domains`` — globally unique on hostname (not
scoped to organization_id): a second organization must never be able
to even create a local row for a hostname another organization already
holds. Also adds the deferred FK on
``organization_email_settings.active_domain_id`` (SUB-J Task 1 added
the column with no constraint since this table didn't exist yet).
Purely additive.

Revision ID: notif_0020
Revises: notif_0019
Create Date: 2026-12-11
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "notif_0020"
down_revision: str | None = "notif_0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "organization_email_domains",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("resend_domain_id", sa.String(length=100), nullable=True),
        sa.Column("hostname", sa.String(length=255), nullable=False),
        sa.Column("region", sa.String(length=50), nullable=False, server_default="us-east-1"),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="not_started"),
        sa.Column("dns_records", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"]),
        sa.UniqueConstraint("hostname", name="uq_organization_email_domains_hostname"),
    )
    op.create_index(
        "ix_organization_email_domains_organization_id",
        "organization_email_domains",
        ["organization_id"],
    )

    op.create_foreign_key(
        "fk_organization_email_settings_active_domain_id",
        "organization_email_settings",
        "organization_email_domains",
        ["active_domain_id"],
        ["id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_organization_email_settings_active_domain_id",
        "organization_email_settings",
        type_="foreignkey",
    )
    op.drop_index(
        "ix_organization_email_domains_organization_id",
        table_name="organization_email_domains",
    )
    op.drop_table("organization_email_domains")
