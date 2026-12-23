"""treasury: widen ``TreasuryEntry.kind`` CHECK to add ``payment_out``
(financial architecture program, F6, Task 13 — the refund-funding
cascade).

``tre_0010`` added ``payment_in`` for Task 12's payment posting and
explicitly deferred its symmetric outflow: *"A future payment-side
outflow (e.g. a refund posting, F6 Task 13) will need its own symmetric
``payment_out`` kind — intentionally not added here, since nothing in
this migration's own scope writes one yet and an unused CHECK value
would be undetectable dead schema until that task lands with its own
test coverage."* This is that task, and this migration is that value.

Why a new kind rather than reusing an existing one: a refund outflow is
neither half of a ``transfer`` pair (there is no matching inflow leg —
the money leaves the clinic entirely), nor a ``correction_out`` (which
means "the ledger was recorded wrongly and an operator adjusted it" —
mislabeling a genuine refund as an audit correction would corrupt the
ledger's own meaning, exactly the reasoning ``tre_0010`` gives for not
reusing ``correction_in``/``opening`` for a payment inflow).

``payment_out`` is an **outflow**: ``TreasuryService._SIGN`` gains an
explicit ``-1`` entry (unlike ``payment_in``, whose positive entry is
only documentation — ``balances()``'s ``case()`` defaults any kind
absent from the negative list to ``+1``, so for an outflow the entry is
genuinely load-bearing, not decorative). No column-width change needed:
``kind`` is ``String(16)`` and ``payment_out`` is 11 characters.

``downgrade()`` narrows the CHECK back to ``tre_0010``'s six values —
safe only if no row has ever used ``payment_out`` by then, the same
caveat as every other CHECK-narrowing downgrade in this module.

Revision ID: tre_0011
Revises: tre_0010
Create Date: 2026-12-23
"""

from collections.abc import Sequence

from alembic import op

revision: str = "tre_0011"
down_revision: str | None = "tre_0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_KINDS = (
    "'transfer_out', 'transfer_in', 'correction_in', 'correction_out', 'opening', 'payment_in'"
)
_NEW_KINDS = f"{_OLD_KINDS}, 'payment_out'"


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
