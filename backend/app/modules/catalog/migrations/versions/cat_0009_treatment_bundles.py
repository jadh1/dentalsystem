"""catalog: treatment bundles (GitHub #50, DF-49 · B10).

A bundle ties together N existing ``treatment_catalog_items`` with a
quantity each, plus a flat ``bundle_price``. No discount field is
stored — the discount a bundle implies is always derived at
consumption time from the live sum of member prices.

Revision ID: cat_0009
Revises: cat_0008
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "cat_0009"
down_revision: str | None = "cat_0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "treatment_bundles",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "clinic_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("clinics.id"), nullable=False
        ),
        sa.Column("names", postgresql.JSONB, nullable=False, server_default="{}"),
        sa.Column("descriptions", postgresql.JSONB, nullable=True, server_default="{}"),
        sa.Column("bundle_price", sa.Numeric(10, 2), nullable=False),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            onupdate=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index("idx_treatment_bundles_clinic", "treatment_bundles", ["clinic_id"])
    op.create_index("idx_treatment_bundles_active", "treatment_bundles", ["clinic_id", "is_active"])

    op.create_table(
        "treatment_bundle_members",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "bundle_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("treatment_bundles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "catalog_item_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("treatment_catalog_items.id"),
            nullable=False,
        ),
        sa.Column("quantity", sa.Integer, nullable=False, server_default="1"),
        sa.Column("sequence", sa.Integer, nullable=False, server_default="0"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            onupdate=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint("bundle_id", "catalog_item_id", name="uq_bundle_member_bundle_item"),
    )
    op.create_index("idx_bundle_members_bundle", "treatment_bundle_members", ["bundle_id"])
    op.create_index(
        "idx_bundle_members_catalog_item", "treatment_bundle_members", ["catalog_item_id"]
    )


def downgrade() -> None:
    op.drop_index("idx_bundle_members_catalog_item", table_name="treatment_bundle_members")
    op.drop_index("idx_bundle_members_bundle", table_name="treatment_bundle_members")
    op.drop_table("treatment_bundle_members")
    op.drop_index("idx_treatment_bundles_active", table_name="treatment_bundles")
    op.drop_index("idx_treatment_bundles_clinic", table_name="treatment_bundles")
    op.drop_table("treatment_bundles")
