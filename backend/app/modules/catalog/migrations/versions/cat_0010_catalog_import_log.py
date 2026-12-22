"""catalog: catalog_import_logs audit table (GitHub #51, DF-50 · B11).

One row per non-dry-run CSV/XLSX import commit, mirrors
patients.pat_0006_patient_import_log.py with an added updated_count
(catalog import supports both create and update rows, patients' is
create-only).

Revision ID: cat_0010
Revises: cat_0009
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "cat_0010"
down_revision: str | None = "cat_0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "catalog_import_logs",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("clinic_id", sa.UUID(), sa.ForeignKey("clinics.id"), nullable=False),
        sa.Column("source", sa.String(length=10), nullable=False),
        sa.Column("total_rows", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("skipped_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("performed_by_user_id", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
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
    op.create_index(
        "idx_catalog_import_logs_clinic", "catalog_import_logs", ["clinic_id", "created_at"]
    )


def downgrade() -> None:
    op.drop_index("idx_catalog_import_logs_clinic", table_name="catalog_import_logs")
    op.drop_table("catalog_import_logs")
