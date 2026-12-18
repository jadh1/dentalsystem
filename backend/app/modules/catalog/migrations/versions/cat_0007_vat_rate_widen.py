"""catalog: VatType.rate widened to Numeric(6, 3).

FIN-14 follow-up (GitHub #9, DF-08). Numeric(5, 3) only fits up to
99.999 — the documented upper boundary of exactly 100 didn't fit,
even though it's otherwise a permitted value. Widening the integer
part by one digit is lossless for every existing value.

Revision ID: cat_0007
Revises: cat_0006
Create Date: 2026-12-18
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "cat_0007"
down_revision: str | None = "cat_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "vat_types",
        "rate",
        type_=sa.Numeric(6, 3),
        existing_type=sa.Numeric(5, 3),
    )


def downgrade() -> None:
    op.alter_column(
        "vat_types",
        "rate",
        type_=sa.Numeric(5, 3),
        existing_type=sa.Numeric(6, 3),
    )
