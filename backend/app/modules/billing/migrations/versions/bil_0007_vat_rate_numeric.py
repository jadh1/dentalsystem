"""billing: InvoiceItem.vat_rate becomes Numeric, not Float.

FIN-14, same reasoning as catalog's ``cat_0006`` (VatType.rate) — this
column is the snapshot taken from that same rate at invoice-item
creation time, so it must carry the same precision guarantee.

Revision ID: bil_0007
Revises: bil_0006
Create Date: 2026-12-16
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "bil_0007"
down_revision: str | None = "bil_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "invoice_items",
        "vat_rate",
        type_=sa.Numeric(5, 3),
        existing_type=sa.Float(),
        postgresql_using="vat_rate::numeric(5, 3)",
    )


def downgrade() -> None:
    op.alter_column(
        "invoice_items",
        "vat_rate",
        type_=sa.Float(),
        existing_type=sa.Numeric(5, 3),
        postgresql_using="vat_rate::double precision",
    )
