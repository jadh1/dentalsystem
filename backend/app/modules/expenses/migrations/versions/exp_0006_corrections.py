"""expenses: ExpenseCorrection — audit trail for correcting a posted expense
(financial architecture program, F6, Task 21).

One row per correction, snapshotting the *pre-correction* state of every
field `correct_expense` (Task 22) may change — same "insert a new audit
row, never mutate/delete history" convention this whole program follows
for `TreasuryEntry`/`FundConsumption`/`CardSettlement`'s reversal columns.

``previous_posting_reference`` is the one field this plan's own review
raised a real tension over: "preserve the actual resolved posting
reference" vs. "an override hint alone isn't authoritative." Resolved by
storing the **key `expenses` itself generated and published** for the
original posting (e.g. ``f"expense:{expense_id}"``, the same convention
``posting.py``'s own ``f"payment:{payment_id}"`` idempotency keys use) —
a traceable reference this module legitimately knows, since it's the key
*it* generated, **never** "the actual account the money posted to," which
only `treasury`'s own ledger knows and which `expenses` structurally
cannot store without creating a cross-module dependency this program's
own Global Constraints forbid (`expenses.manifest.depends` stays `[]`
except `media`). Nullable: an `Expense` that was never posted (created
`payment_status='unpaid'`, which never publishes `EXPENSE_RECORDED` —
Task 22) has no posting reference to snapshot.

``idempotency_key`` is UNIQUE (not per-clinic-partial, since a correction
always targets one already-clinic-scoped `expense_id`) — makes a retried
correction request return the original audit row rather than writing a
second one; `correct_expense`'s own `begin_nested()`/`IntegrityError`
handling (Task 22) is what actually enforces this, this index is the real
race-closer underneath it.

Revision ID: exp_0006
Revises: exp_0005
Create Date: 2026-12-24
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "exp_0006"
down_revision: str | None = "exp_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "expense_corrections",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("expense_id", sa.UUID(), nullable=False),
        sa.Column("corrected_by", sa.UUID(), nullable=True),
        sa.Column("corrected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("previous_amount", sa.Numeric(13, 3), nullable=False),
        sa.Column("previous_expense_date", sa.Date(), nullable=False),
        sa.Column("previous_category", sa.String(length=20), nullable=False),
        sa.Column("previous_currency", sa.String(length=3), nullable=False),
        sa.Column("previous_method", sa.String(length=20), nullable=False),
        sa.Column("previous_payment_status", sa.String(length=10), nullable=False),
        sa.Column("previous_posting_reference", sa.String(length=100), nullable=True),
        sa.Column("idempotency_key", sa.String(length=100), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["expense_id"], ["expenses.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["corrected_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key"),
        sa.CheckConstraint("reason != ''", name="ck_expense_corrections_reason_not_empty"),
    )
    op.create_index("ix_expense_corrections_expense_id", "expense_corrections", ["expense_id"])
    op.create_index("ix_expense_corrections_corrected_by", "expense_corrections", ["corrected_by"])


def downgrade() -> None:
    op.drop_table("expense_corrections")
