"""treasury: participate in the organization-currency-change lock
(financial architecture program F2 correction, 2026-12-17).

Attaches core's shared ``fn_lock_org_currency_change()`` trigger
function (migration ``0025``, see its own docstring for the full
rationale) to ``treasury_entries`` — one of the six tables
``organization_has_financial_activity`` (§7) checks. Every INSERT now
takes a shared advisory lock on its clinic's organization before
proceeding.

``depends_on = ("0025",)`` so Alembic orders the shared function's
creation before this trigger regardless of which branch head runs
next. This module is removable — its table may not exist in every
deployment at the time core migrations run, which is exactly why this
trigger lives in the module's own branch rather than core's: it is only
ever applied when this module's own migrations run, i.e. when the
module is actually installed.

Revision ID: tre_0002
Revises: tre_0001
Create Date: 2026-12-17
"""

from collections.abc import Sequence

from alembic import op

revision: str = "tre_0002"
down_revision: str | None = "tre_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = ("0025",)


def upgrade() -> None:
    op.execute(
        """
        CREATE TRIGGER trg_lock_currency_treasury_entries
        BEFORE INSERT ON treasury_entries
        FOR EACH ROW EXECUTE FUNCTION fn_lock_org_currency_change()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_lock_currency_treasury_entries ON treasury_entries")
