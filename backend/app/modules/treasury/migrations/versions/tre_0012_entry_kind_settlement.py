"""treasury: widen ``TreasuryEntry.kind`` CHECK to add ``settlement_out``/
``settlement_in`` (financial architecture program, F6, Task 15 —
``SettlementService.confirm_settlement``).

``confirm_settlement`` posts exactly three legs per settlement: two
outflows from the ``card_clearing`` account (``net_amount`` and
``fee_amount``, together removing the settlement's full ``gross_amount``
from clearing) and one inflow of ``net_amount`` into the ``bank``
account. None of the existing kinds fit: neither outflow is half of a
``transfer`` pair (no matching inflow leg on another settlement-side
account — the fee genuinely leaves the clinic) and the inflow is not a
``payment_in`` (nothing was paid — money is moving *within* the
settlement's own accounting, from a pending-settlement account to a
settled one).

**Two new values, not three.** Following the established
``{noun}_{direction}`` naming convention (``transfer_out``/``transfer_in``,
``correction_in``/``correction_out``, ``payment_in``/``payment_out``), the
*direction* is what ``kind`` encodes — not the *purpose* distinction
between the two outflow legs (clearing's net draw-down vs. its fee
draw-down). That distinction already lives in each leg's own derived
idempotency-key suffix (``{key}:clearing_net`` vs. ``{key}:clearing_fee``,
see ``settlement.py``), so both outflow legs share one kind,
``settlement_out``; the inflow leg gets ``settlement_in``.

``settlement_out``/``settlement_in`` are both well under ``kind``'s
existing ``String(16)`` width (14 and 13 characters) — no column-width
change needed, same as every prior widening of this CHECK.

``settlement_out`` is a genuine, load-bearing addition to
``TreasuryService._SIGN`` (negative — an outflow from clearing), the same
way ``tre_0011``'s ``payment_out`` was: ``balances()``'s own ``case()``
defaults any kind absent from the negative list to ``+1``, so an omitted
outflow kind would be summed as a positive inflow. ``settlement_in`` is
only a documentation entry, like ``payment_in`` before it — ``case()``'s
default already produces the correct ``+1`` for any kind not listed as
negative.

``downgrade()`` narrows the CHECK back to ``tre_0011``'s seven values —
safe only if no row has ever used either new value by then, the same
caveat as every other CHECK-narrowing downgrade in this module.

Revision ID: tre_0012
Revises: tre_0011
Create Date: 2026-12-23
"""

from collections.abc import Sequence

from alembic import op

revision: str = "tre_0012"
down_revision: str | None = "tre_0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_KINDS = (
    "'transfer_out', 'transfer_in', 'correction_in', 'correction_out', 'opening', "
    "'payment_in', 'payment_out'"
)
_NEW_KINDS = f"{_OLD_KINDS}, 'settlement_out', 'settlement_in'"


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
