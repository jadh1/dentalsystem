"""budget: participate in the organization-currency-change lock
(financial architecture program F2 correction, 2026-12-17).

Attaches core's shared ``fn_lock_org_currency_change()`` trigger
function (migration ``0025``, see its own docstring for the full
rationale) to ``budgets`` — one of the six tables
``organization_has_financial_activity`` (§7) checks, specifically for
any budget whose status reaches ``accepted``/``completed``. The trigger
fires on INSERT or on an UPDATE that touches ``status``, but only
actually takes the lock when the *new* status qualifies (``WHEN
(NEW.status IN ('accepted', 'completed'))``), matching the existence
check's own condition exactly — a draft/sent/rejected/expired budget
doesn't count as financial activity.

``depends_on = ("0025",)`` so Alembic orders the shared function's
creation before this trigger regardless of which branch head runs
next.

Revision ID: bud_0005
Revises: bud_0004
Create Date: 2026-12-17
"""

from collections.abc import Sequence

from alembic import op

revision: str = "bud_0005"
down_revision: str | None = "bud_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = ("0025",)


def upgrade() -> None:
    op.execute(
        """
        CREATE TRIGGER trg_lock_currency_budgets
        BEFORE INSERT OR UPDATE OF status ON budgets
        FOR EACH ROW WHEN (NEW.status IN ('accepted', 'completed'))
        EXECUTE FUNCTION fn_lock_org_currency_change()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_lock_currency_budgets ON budgets")
