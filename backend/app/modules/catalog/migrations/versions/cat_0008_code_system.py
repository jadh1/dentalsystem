"""catalog: explicit code-system/version identity on treatment_catalog_items
(GitHub #49, DF-48 · B9).

Two parallel nomenclatures (CCAM, CDT, ...) can legitimately reuse the
same literal code string for unrelated treatments. ``internal_code``
alone could not distinguish them. ``code_system`` (default "internal" —
the clinic's own code namespace, preserving every existing row's
current meaning unchanged) and ``code_system_version`` make the system
explicit; the uniqueness constraint widens from (clinic, code) to
(clinic, code_system, code).

Revision ID: cat_0008
Revises: cat_0007
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "cat_0008"
down_revision: str | None = "cat_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "treatment_catalog_items",
        sa.Column(
            "code_system",
            sa.String(length=20),
            nullable=False,
            server_default="internal",
        ),
    )
    op.add_column(
        "treatment_catalog_items",
        sa.Column("code_system_version", sa.String(length=20), nullable=True),
    )
    op.drop_index("uq_catalog_item_clinic_code", table_name="treatment_catalog_items")
    op.create_index(
        "uq_catalog_item_clinic_system_code",
        "treatment_catalog_items",
        ["clinic_id", "code_system", "internal_code"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_catalog_item_clinic_system_code", table_name="treatment_catalog_items")
    op.create_index(
        "uq_catalog_item_clinic_code",
        "treatment_catalog_items",
        ["clinic_id", "internal_code"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.drop_column("treatment_catalog_items", "code_system_version")
    op.drop_column("treatment_catalog_items", "code_system")
