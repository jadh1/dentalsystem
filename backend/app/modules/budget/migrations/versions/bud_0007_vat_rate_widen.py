"""budget: BudgetItem.vat_rate widened to Numeric(6, 3).

FIN-14 follow-up (GitHub #9, DF-08), same reasoning and same revision
as catalog's ``cat_0007`` / billing's ``bil_0012`` — Numeric(5, 3) only
fits up to 99.999, so the documented upper boundary of exactly 100
didn't fit this snapshot column either.

Revision ID: bud_0007
Revises: bud_0006
Create Date: 2026-12-18
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "bud_0007"
down_revision: str | None = "bud_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "budget_items",
        "vat_rate",
        type_=sa.Numeric(6, 3),
        existing_type=sa.Numeric(5, 3),
    )


def downgrade() -> None:
    op.alter_column(
        "budget_items",
        "vat_rate",
        type_=sa.Numeric(5, 3),
        existing_type=sa.Numeric(6, 3),
    )
