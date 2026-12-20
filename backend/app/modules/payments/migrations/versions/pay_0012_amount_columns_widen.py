"""payments: widen amount columns to Numeric(13, 3).

GitHub #10 (DF-09 · CUR-DB): ``payments.amount``,
``payments.base_currency_equivalent``, ``payment_allocations.amount``
and ``refunds.amount`` were all ``Numeric(12, 2)`` — a 3-decimal
currency (KWD/BHD/OMR) can't be stored exactly at 2 decimal places, so
a valid amount like 12.345 silently lost its third digit on write.
Widened scale from 2 to 3 (one more decimal place) while keeping the
same 10 integer digits headroom (12,2 -> 13,3), matching the
``pay_0011``/``cat_0007``/``bil_0012``/``bud_0007`` widen precedent.

Revision ID: pay_0012
Revises: pay_0011
Create Date: 2026-12-20
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "pay_0012"
down_revision: str | None = "pay_0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_COLUMNS = [
    ("payments", "amount"),
    ("payments", "base_currency_equivalent"),
    ("payment_allocations", "amount"),
    ("refunds", "amount"),
]


def upgrade() -> None:
    for table, column in _COLUMNS:
        op.alter_column(
            table,
            column,
            type_=sa.Numeric(13, 3),
            existing_type=sa.Numeric(12, 2),
        )


def downgrade() -> None:
    for table, column in _COLUMNS:
        op.alter_column(
            table,
            column,
            type_=sa.Numeric(12, 2),
            existing_type=sa.Numeric(13, 3),
        )
