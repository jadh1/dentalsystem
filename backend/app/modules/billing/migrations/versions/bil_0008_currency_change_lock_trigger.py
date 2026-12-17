"""billing: participate in the organization-currency-change lock
(financial architecture program F2 correction, 2026-12-17).

Attaches core's shared ``fn_lock_org_currency_change()`` trigger
function (migration ``0025``, see its own docstring for the full
rationale) to ``invoices`` — one of the six tables
``organization_has_financial_activity`` (§7) checks, specifically for
any invoice whose status leaves ``draft``. The trigger fires on INSERT
or on an UPDATE that touches ``status``, but only actually takes the
lock when the *new* status is non-draft (``WHEN (NEW.status <>
'draft')``) — a draft invoice being created or edited doesn't count as
financial activity, matching the existence check's own
``x.status <> 'draft'`` condition exactly.

``depends_on = ("0025",)`` so Alembic orders the shared function's
creation before this trigger regardless of which branch head runs
next.

Revision ID: bil_0008
Revises: bil_0007
Create Date: 2026-12-17
"""

from collections.abc import Sequence

from alembic import op

revision: str = "bil_0008"
down_revision: str | None = "bil_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = ("0025",)


def upgrade() -> None:
    op.execute(
        """
        CREATE TRIGGER trg_lock_currency_invoices
        BEFORE INSERT OR UPDATE OF status ON invoices
        FOR EACH ROW WHEN (NEW.status <> 'draft')
        EXECUTE FUNCTION fn_lock_org_currency_change()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_lock_currency_invoices ON invoices")
