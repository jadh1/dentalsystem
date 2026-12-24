"""treasury: widen ``TreasuryEntry.kind`` CHECK to add ``expense_out``/
``expense_in`` (financial architecture program, F6, Task 23 —
``posting.post_expense_recorded``/``_corrected``/``_reversed``).

An expense paid in cash/by bank/card/check is real money leaving a
``cash``/``bank`` account immediately — unlike a card *payment* (pending
until settled), there is no clearing concept on the outflow side, so
these two kinds are posted ``status='confirmed'`` from the moment they
exist, the same way ``payment_out``/``settlement_out`` are.

Following the established ``{noun}_{direction}`` convention
(``transfer``/``correction``/``payment``/``settlement``/``reversal``),
the noun here is ``expense``: ``expense_out`` (11 chars) / ``expense_in``
(10 chars), both well under ``kind``'s existing ``String(16)`` — no
column-width change needed, same as every prior widening of this CHECK.

``expense_out`` is a genuine, load-bearing addition to
``TreasuryService._SIGN`` (negative — an outflow). ``expense_in`` is
only a documentation entry, like every other inflow kind before it —
``balances()``'s own ``case()`` already defaults any kind absent from
the negative list to ``+1``.

``downgrade()`` narrows the CHECK back to ``tre_0013``'s eleven values —
safe only if no row has ever used either new value by then, the same
caveat as every other CHECK-narrowing downgrade in this module.

Revision ID: tre_0014
Revises: tre_0013
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op

revision: str = "tre_0014"
down_revision: str | None = "tre_0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_KINDS = (
    "'transfer_out', 'transfer_in', 'correction_in', 'correction_out', 'opening', "
    "'payment_in', 'payment_out', 'settlement_out', 'settlement_in', "
    "'reversal_out', 'reversal_in'"
)
_NEW_KINDS = f"{_OLD_KINDS}, 'expense_out', 'expense_in'"


def upgrade() -> None:
    op.drop_constraint("ck_treasury_entries_kind", "treasury_entries", type_="check")
    op.create_check_constraint(
        "ck_treasury_entries_kind",
        "treasury_entries",
        f"kind IN ({_NEW_KINDS})",
    )


def downgrade() -> None:
    op.drop_constraint("ck_treasury_entries_kind", "treasury_entries", type_="check")
    op.create_check_constraint(
        "ck_treasury_entries_kind",
        "treasury_entries",
        f"kind IN ({_OLD_KINDS})",
    )
