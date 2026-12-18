"""billing: InvoiceItem.vat_rate widened to Numeric(6, 3).

FIN-14 follow-up (GitHub #9, DF-08), same reasoning and same revision
as catalog's ``cat_0007`` — Numeric(5, 3) only fits up to 99.999, so
the documented upper boundary of exactly 100 didn't fit this snapshot
column either.

Revision ID: bil_0012
Revises: bil_0011
Create Date: 2026-12-18
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "bil_0012"
down_revision: str | None = "bil_0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "invoice_items",
        "vat_rate",
        type_=sa.Numeric(6, 3),
        existing_type=sa.Numeric(5, 3),
    )


def downgrade() -> None:
    op.alter_column(
        "invoice_items",
        "vat_rate",
        type_=sa.Numeric(5, 3),
        existing_type=sa.Numeric(6, 3),
    )
