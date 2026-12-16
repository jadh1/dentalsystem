"""expenses: soft delete.

``ExpenseService.delete_expense`` hard-deleted the row (FIN-09): rent,
salaries and other fixed-cost rows — exactly the data a clinic most needs
to keep for audit/accounting — were unrecoverable the moment a staff
member mis-clicked delete. Adds nullable ``deleted_at``; the service now
sets it instead of issuing a DELETE, and every read path filters it out.

Revision ID: exp_0002
Revises: exp_0001
Create Date: 2026-12-16
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "exp_0002"
down_revision: str | None = "exp_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "expenses",
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("expenses", "deleted_at")
