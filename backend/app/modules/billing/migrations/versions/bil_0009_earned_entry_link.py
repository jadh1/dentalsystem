"""billing: invoice_items gains earned_entry_id (financial
architecture program F3, DIR-01 — direct treatment-to-invoice
linkage).

Additive, nullable FK to `payments.patient_earned_entries.id` — the
legal cross-module direction (billing depends on payments, ADR 0010;
the reverse is forbidden). Links an invoice line to the direct,
budget-free earned entry it was invoiced from — `NULL` for every other
line (budget-linked via `budget_item_id`, manual, or catalog-direct
with no earned entry).

Revision ID: bil_0009
Revises: bil_0008
Create Date: 2026-12-17
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "bil_0009"
down_revision: str | None = "bil_0008"
branch_labels: str | Sequence[str] | None = None
# patient_earned_entries is created by payments' pay_0001 — same shape as
# bil_0004's own depends_on=("pay_0001",) for the invoice_payments FK.
depends_on: str | Sequence[str] | None = ("pay_0001",)


def upgrade() -> None:
    op.add_column("invoice_items", sa.Column("earned_entry_id", sa.UUID(), nullable=True))
    op.create_foreign_key(
        "fk_invoice_items_earned_entry_id",
        "invoice_items",
        "patient_earned_entries",
        ["earned_entry_id"],
        ["id"],
    )
    op.create_index("idx_invoice_items_earned_entry", "invoice_items", ["earned_entry_id"])


def downgrade() -> None:
    op.drop_index("idx_invoice_items_earned_entry", table_name="invoice_items")
    op.drop_constraint("fk_invoice_items_earned_entry_id", "invoice_items", type_="foreignkey")
    op.drop_column("invoice_items", "earned_entry_id")
