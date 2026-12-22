"""payments: payment_allocations gains reserved_for_budget_id (SET-01,
financial architecture program F4).

An ``on_account`` allocation may now be earmarked for one specific
future budget (a deposit collected against a quote that has not yet
produced an invoice). Reserved rows are excluded from Available
Unrestricted Credit (``billing.PatientReceivableService
.get_patient_receivable``) until their named budget is actually
billed, at which point billing's ``payment_bridge`` converts the row
to a plain ``target_type='budget'`` allocation (see
``payments.workflow.release_reserved_advances_for_budget``) so the
existing FIFO sweep picks it up — no parallel FIFO mechanism.

Revision ID: pay_0009
Revises: pay_0008
Create Date: 2026-12-17
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "pay_0009"
down_revision: str | None = "pay_0008"
branch_labels: str | Sequence[str] | None = None
# budgets is created by budget's bud_0001 — same shape as bil_0004's own
# depends_on=("pay_0001",) for a cross-module FK.
depends_on: str | Sequence[str] | None = ("bud_0001",)


def upgrade() -> None:
    op.add_column(
        "payment_allocations",
        sa.Column("reserved_for_budget_id", sa.UUID(), nullable=True),
    )
    op.create_foreign_key(
        "fk_payment_allocations_reserved_for_budget_id",
        "payment_allocations",
        "budgets",
        ["reserved_for_budget_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        "idx_alloc_reserved_for_budget",
        "payment_allocations",
        ["clinic_id", "reserved_for_budget_id"],
    )
    op.create_check_constraint(
        "ck_alloc_reserved_on_account_only",
        "payment_allocations",
        "(target_type = 'on_account') OR (reserved_for_budget_id IS NULL)",
    )


def downgrade() -> None:
    op.drop_constraint("ck_alloc_reserved_on_account_only", "payment_allocations", type_="check")
    op.drop_index("idx_alloc_reserved_for_budget", table_name="payment_allocations")
    op.drop_constraint(
        "fk_payment_allocations_reserved_for_budget_id",
        "payment_allocations",
        type_="foreignkey",
    )
    op.drop_column("payment_allocations", "reserved_for_budget_id")
