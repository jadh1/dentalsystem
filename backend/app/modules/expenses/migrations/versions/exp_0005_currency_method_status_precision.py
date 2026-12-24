"""expenses: currency/method/payment_status/source_ref, Numeric(13,3) widening
(financial architecture program, F6, Task 21).

``amount`` widens from ``Numeric(10, 2)`` to ``Numeric(13, 3)`` — same
precedent and reasoning as every other money column this program has
touched (``Payment.amount``, `TreasuryEntry.amount`, ...): a 3-decimal
currency (KWD/BHD/OMR) must not be silently rounded. Existing values are
preserved exactly (widening a column's scale/precision upward is a safe
numeric reinterpretation, not a lossy conversion).

``currency`` — NOT NULL, ``server_default='USD'`` (root CLAUDE.md's own
"Default currency is USD, never EUR" convention) so every pre-existing row
backfills to a real, correct value in this one ALTER rather than being left
nullable with every later query having to special-case it.

``method`` — NOT NULL, ``server_default='other'``. Deliberately **not**
reusing ``payments.PAYMENT_METHODS`` (insurance/upi/netbanking describe how
a *patient* pays a clinic, meaningless for how a clinic pays a vendor/rent/
payroll) — a smaller, expense-appropriate set instead:
``cash | bank_transfer | card | check | other``. ``'other'``, not a guess
like ``'cash'`` or ``'bank_transfer'``, is the honest backfill default for
every expense row recorded before this column existed — this module has no
way to know how a historical rent/payroll/utility payment was actually
made, and asserting one of the specific methods would be fabricating data.

``payment_status`` — NOT NULL, ``server_default='paid'`` (``paid | unpaid``).
Every pre-existing row was, implicitly, already paid — there was no
"recorded but not yet paid" concept before this column existed, so
backfilling to ``'paid'`` preserves exactly what every existing row already
meant.

``source_ref`` — nullable ``String(100)``, **never accepted on any
public-facing schema** (``ExpenseCreate``/``ExpenseUpdate`` — Global
Constraints, this plan's own text). Tags a system-generated row created by
`expenses`' own ``TREASURY_FEE_RECORDED``/``_ADJUSTED``/``_REVERSED``
subscriber (Task 23) — e.g. ``f"settlement_fee:{settlement_id}"`` — so
``correct_expense``/``delete_expense``/``mark_paid`` (Task 22) can reject
acting on it through the ordinary user-facing endpoints. The partial unique
index (``source_ref IS NOT NULL``) is what makes a redelivered fee event
idempotent at the database level, same shape as the module's own existing
``uq_expenses_clinic_idempotency`` (``exp_0004``) for CSV import.

Revision ID: exp_0005
Revises: exp_0004
Create Date: 2026-12-24
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "exp_0005"
down_revision: str | None = "exp_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_METHODS = "'cash', 'bank_transfer', 'card', 'check', 'other'"
_STATUSES = "'paid', 'unpaid'"


def upgrade() -> None:
    op.alter_column(
        "expenses",
        "amount",
        type_=sa.Numeric(13, 3),
        existing_type=sa.Numeric(10, 2),
    )
    op.add_column(
        "expenses",
        sa.Column("currency", sa.String(length=3), nullable=False, server_default="USD"),
    )
    op.add_column(
        "expenses",
        sa.Column("method", sa.String(length=20), nullable=False, server_default="other"),
    )
    op.create_check_constraint(
        "ck_expenses_method",
        "expenses",
        f"method IN ({_METHODS})",
    )
    op.add_column(
        "expenses",
        sa.Column("payment_status", sa.String(length=10), nullable=False, server_default="paid"),
    )
    op.create_check_constraint(
        "ck_expenses_payment_status",
        "expenses",
        f"payment_status IN ({_STATUSES})",
    )
    op.add_column(
        "expenses",
        sa.Column("source_ref", sa.String(length=100), nullable=True),
    )
    op.create_index(
        "uq_expenses_clinic_source_ref",
        "expenses",
        ["clinic_id", "source_ref"],
        unique=True,
        postgresql_where=sa.text("source_ref IS NOT NULL"),
    )


def downgrade() -> None:
    # The final narrowing step (Numeric(13,3) -> (10,2)) is safe only if no
    # row has ever actually used the third decimal digit or a value past 2
    # integer-digit headroom since this migration applied — same caveat as
    # every other precision-narrowing downgrade in this program.
    op.drop_index("uq_expenses_clinic_source_ref", table_name="expenses")
    op.drop_column("expenses", "source_ref")
    op.drop_constraint("ck_expenses_payment_status", "expenses", type_="check")
    op.drop_column("expenses", "payment_status")
    op.drop_constraint("ck_expenses_method", "expenses", type_="check")
    op.drop_column("expenses", "method")
    op.drop_column("expenses", "currency")
    op.alter_column(
        "expenses",
        "amount",
        type_=sa.Numeric(10, 2),
        existing_type=sa.Numeric(13, 3),
    )
