"""treasury: cross-currency transfer fields on ``treasury_entries``
(financial architecture program, F6).

Adds three nullable columns so a cross-currency transfer's two legs
(``transfer_out``/``transfer_in``) can each record the *other* currency's
own rate/amount on themselves, without changing this table's append-only
shape or touching any pre-existing row:

- ``fx_rate`` — ``Numeric(18, 6)``, the same exchange-rate precision this
  program already established for ``organization_exchange_rate_history
  .rate`` and ``Payment.fx_rate_applied``. **Not** ``Numeric(13, 3)`` —
  that precision belongs to this table's own *money* amounts
  (``amount``), not a rate.
- ``counter_amount`` — ``Numeric(13, 3)``, matching ``amount`` exactly: it
  IS a money amount, just the *other* currency's amount on this same leg.
- ``counter_currency`` — ``String(3)``, a bare ISO 4217 code.

No CHECK constraint ties these together (e.g. ``amount * fx_rate =
counter_amount``) and no index is added — these columns are read and
displayed alongside the entry they're on, never queried by. Both belong
to the later task that actually writes cross-currency transfers, not this
schema-only migration. Mirrors the ``tre_0006``/CUR-04 precedent
(``TreasuryEntry.source_type``/``origin_payment_id``, ``Payment
.fx_rate_applied``/``base_currency_equivalent``): plain nullable columns,
no backfill, no row rewritten.

Revision ID: tre_0009
Revises: tre_0008
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "tre_0009"
down_revision: str | None = "tre_0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("treasury_entries", sa.Column("fx_rate", sa.Numeric(18, 6), nullable=True))
    op.add_column(
        "treasury_entries", sa.Column("counter_amount", sa.Numeric(13, 3), nullable=True)
    )
    op.add_column(
        "treasury_entries", sa.Column("counter_currency", sa.String(length=3), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("treasury_entries", "counter_currency")
    op.drop_column("treasury_entries", "counter_amount")
    op.drop_column("treasury_entries", "fx_rate")
