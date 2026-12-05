"""core — add clinics.brand_color column.

Phase 7 B18 "centralized branding config": a clinic-level hex accent
color, the single source of truth email templates and PDF generators
can read instead of each hardcoding its own blue (#2563eb everywhere
today). Mirrors 0004's ``legal_name`` precedent for a plain nullable
clinic column.

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "clinics",
        sa.Column("brand_color", sa.String(length=7), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("clinics", "brand_color")
