"""payments: PatientEarnedEntry.vat_rate widened to Numeric(6, 3).

FIN-14 follow-up (GitHub #9, DF-08), same reasoning and same revision
as catalog's ``cat_0007`` / billing's ``bil_0012`` / budget's
``bud_0007`` — Numeric(5, 3) only fits up to 99.999, so the documented
upper boundary of exactly 100 didn't fit this snapshot column either.

Revision ID: pay_0011
Revises: pay_0010
Create Date: 2026-12-18
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "pay_0011"
down_revision: str | None = "pay_0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "patient_earned_entries",
        "vat_rate",
        type_=sa.Numeric(6, 3),
        existing_type=sa.Numeric(5, 3),
    )


def downgrade() -> None:
    op.alter_column(
        "patient_earned_entries",
        "vat_rate",
        type_=sa.Numeric(5, 3),
        existing_type=sa.Numeric(6, 3),
    )
