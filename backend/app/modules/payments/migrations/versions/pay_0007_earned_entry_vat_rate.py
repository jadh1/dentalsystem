"""payments: patient_earned_entries gains vat_rate (financial
architecture program F3, DIR-01).

Additive, nullable. The tax rate frozen at the moment the underlying
treatment was priced (odontogram's `Treatment.vat_rate_snapshot`,
carried through the `odontogram.treatment.performed` event payload) —
so a direct invoice-from-this-entry link preserves the rate that
actually applied, never re-deriving it from a catalog item that may
have since changed. `Numeric(5, 3)`, matching `VatType.rate`/
`InvoiceItem.vat_rate`/`BudgetItem.vat_rate`'s own FIN-14 precision
correction — not `Numeric(5, 2)` like odontogram's own
`vat_rate_snapshot` column still is (a separate, not-yet-closed
FIN-14 follow-up, tracked in the financial architecture program
document, not fixed in this migration).

No FK to any catalog/VatType table — same "no FK on purpose" reasoning
this table's own `treatment_id`/`catalog_item_id` columns already use;
payments must not depend on catalog.

Revision ID: pay_0007
Revises: pay_0006
Create Date: 2026-12-17
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "pay_0007"
down_revision: str | None = "pay_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "patient_earned_entries",
        sa.Column("vat_rate", sa.Numeric(precision=5, scale=3), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("patient_earned_entries", "vat_rate")
