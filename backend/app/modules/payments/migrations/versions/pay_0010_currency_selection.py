"""payments: payments gains fx_rate_applied, base_currency_equivalent,
collection_batch_id (CUR-04 + D7/§11, financial architecture program F4).

A payment can now be collected in either the organization's base or
secondary currency, independent of the clinic's own effective
currency. ``base_currency_equivalent`` (not ``amount``) is what every
``PaymentAllocation`` for the payment sums to. Backfilled as
``amount`` for every existing row — no conversion has ever been
applied to historical payments, so this makes the already-true
implicit assumption explicit rather than changing it.

``collection_batch_id`` groups the Payment rows created by one
mixed-currency Collect Payment action (§11) — a plain key, no FK
target.

Revision ID: pay_0010
Revises: pay_0009
Create Date: 2026-12-17
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "pay_0010"
down_revision: str | None = "pay_0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("payments", sa.Column("fx_rate_applied", sa.Numeric(18, 6), nullable=True))
    op.add_column(
        "payments",
        sa.Column("base_currency_equivalent", sa.Numeric(12, 2), nullable=True),
    )
    op.execute("UPDATE payments SET base_currency_equivalent = amount")
    op.alter_column("payments", "base_currency_equivalent", nullable=False)
    op.add_column("payments", sa.Column("collection_batch_id", sa.UUID(), nullable=True))

    op.create_check_constraint(
        "ck_payments_base_equivalent_positive", "payments", "base_currency_equivalent > 0"
    )
    op.create_check_constraint(
        "ck_payments_fx_rate_positive",
        "payments",
        "fx_rate_applied IS NULL OR fx_rate_applied > 0",
    )
    op.create_index("idx_payments_clinic_batch", "payments", ["clinic_id", "collection_batch_id"])


def downgrade() -> None:
    op.drop_index("idx_payments_clinic_batch", table_name="payments")
    op.drop_constraint("ck_payments_fx_rate_positive", "payments", type_="check")
    op.drop_constraint("ck_payments_base_equivalent_positive", "payments", type_="check")
    op.drop_column("payments", "collection_batch_id")
    op.drop_column("payments", "base_currency_equivalent")
    op.drop_column("payments", "fx_rate_applied")
