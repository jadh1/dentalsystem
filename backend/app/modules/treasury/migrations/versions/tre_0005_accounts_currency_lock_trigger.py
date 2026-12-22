"""treasury: accounts also participate in the organization-currency-
change lock (GitHub #195).

An account's ``opening_balance`` is real funded money (``balance()``/
``balances()`` include it in the account's total) but no
``TreasuryEntry`` is ever posted for it — only ``treasury_entries``
had the shared-lock trigger from ``tre_0002``, so creating a new
funded account could race a concurrent base-currency change exactly
like an un-triggered ``treasury_entries`` insert would have before
that fix. Attaches the same shared ``fn_lock_org_currency_change()``
(core migration ``0025``) to ``treasury_accounts`` INSERT.

Revision ID: tre_0005
Revises: tre_0004
Create Date: 2026-12-22
"""

from collections.abc import Sequence

from alembic import op

revision: str = "tre_0005"
down_revision: str | None = "tre_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = ("0025",)


def upgrade() -> None:
    op.execute(
        """
        CREATE TRIGGER trg_lock_currency_treasury_accounts
        BEFORE INSERT ON treasury_accounts
        FOR EACH ROW EXECUTE FUNCTION fn_lock_org_currency_change()
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP TRIGGER IF EXISTS trg_lock_currency_treasury_accounts ON treasury_accounts"
    )
