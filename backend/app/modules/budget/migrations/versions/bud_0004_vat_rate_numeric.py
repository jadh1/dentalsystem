"""budget — BudgetItem.vat_rate becomes Numeric, not Float.

FIN-14, gap closed in the financial architecture program's F2 phase:
the original FIN-14 audit fixed ``catalog.VatType.rate`` and
``billing.InvoiceItem.vat_rate`` but missed this column — the same
catalog rate snapshotted at the moment a budget line was priced, so it
carries the identical precision risk.

Revision ID: bud_0004
Revises: bud_0003
Create Date: 2026-12-16
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "bud_0004"
down_revision: str | None = "bud_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "budget_items",
        "vat_rate",
        type_=sa.Numeric(5, 3),
        existing_type=sa.Float(),
        postgresql_using="vat_rate::numeric(5, 3)",
    )


def downgrade() -> None:
    op.alter_column(
        "budget_items",
        "vat_rate",
        type_=sa.Float(),
        existing_type=sa.Numeric(5, 3),
        postgresql_using="vat_rate::double precision",
    )
