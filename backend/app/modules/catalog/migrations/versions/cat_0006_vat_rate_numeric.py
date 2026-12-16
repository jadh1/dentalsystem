"""catalog: VatType.rate becomes Numeric, not Float.

FIN-14. A double-precision column round-trips VAT rates (7.7%, 5.5%,
2.1%, ...) through binary floating-point before every downstream
computation, which can drift at the 3rd decimal under repeated
arithmetic. ``USING rate::numeric(5, 3)`` converts existing values
losslessly for every rate this app actually stores (whole and
one-decimal percentages).

Revision ID: cat_0006
Revises: cat_0005
Create Date: 2026-12-16
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "cat_0006"
down_revision: str | None = "cat_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "vat_types",
        "rate",
        type_=sa.Numeric(5, 3),
        existing_type=sa.Float(),
        postgresql_using="rate::numeric(5, 3)",
    )


def downgrade() -> None:
    op.alter_column(
        "vat_types",
        "rate",
        type_=sa.Float(),
        existing_type=sa.Numeric(5, 3),
        postgresql_using="rate::double precision",
    )
