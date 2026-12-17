"""payments: participate in the organization-currency-change lock
(financial architecture program F2 correction, 2026-12-17).

Attaches core's shared ``fn_lock_org_currency_change()`` trigger
function (migration ``0025``, see its own docstring for the full
rationale) to ``patient_earned_entries`` and ``payments`` — two of the
six tables ``organization_has_financial_activity`` (§7) checks. Every
INSERT into either table now takes a shared advisory lock on its
clinic's organization before proceeding, so the base-currency-change
endpoint's exclusive lock can never interleave with one of these
inserts landing on either side of its check-then-change sequence.

``depends_on = ("0025",)`` so Alembic orders the shared function's
creation before this trigger regardless of which branch head runs
next.

Revision ID: pay_0006
Revises: pay_0005
Create Date: 2026-12-17
"""

from collections.abc import Sequence

from alembic import op

revision: str = "pay_0006"
down_revision: str | None = "pay_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = ("0025",)


def upgrade() -> None:
    op.execute(
        """
        CREATE TRIGGER trg_lock_currency_patient_earned_entries
        BEFORE INSERT ON patient_earned_entries
        FOR EACH ROW EXECUTE FUNCTION fn_lock_org_currency_change()
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_lock_currency_payments
        BEFORE INSERT ON payments
        FOR EACH ROW EXECUTE FUNCTION fn_lock_org_currency_change()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_lock_currency_payments ON payments")
    op.execute(
        "DROP TRIGGER IF EXISTS trg_lock_currency_patient_earned_entries "
        "ON patient_earned_entries"
    )
