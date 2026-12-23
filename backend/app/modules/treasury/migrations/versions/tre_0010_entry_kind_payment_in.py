"""treasury: widen ``TreasuryEntry.kind`` CHECK to add ``payment_in``
(financial architecture program, F6, Task 12 — found while implementing
``TreasuryPostingService``).

Task 12's own brief never mentioned a schema change — the brief's
assumption was that ``post_payment_recorded`` only needed to build and
insert a ``TreasuryEntry``. Re-reading ``ck_treasury_entries_kind``
directly before writing any posting code found it only allows
``transfer_out`` | ``transfer_in`` | ``correction_in`` | ``correction_out``
| ``opening`` — none of which correctly describes a payment inflow
(``correction_in``/``opening`` are both semantically wrong: a payment is
neither a manual audit correction nor an account's opening balance, and
mislabeling it as either would corrupt the ledger's own audit trail). A
new, explicit kind is required; this migration is that gap, found and
closed as part of Task 12 rather than filed as a separate follow-up,
since Task 12 cannot insert a single row without it.

``payment_in`` follows the existing ``{noun}_{direction}`` naming
convention (``transfer_in``/``correction_in``) and needs no column-width
change — ``kind`` is already ``String(16)`` (widened in ``tre_0007`` for
``card_clearing``'s own account-kind column, independently sized; the
entry-kind column's own width was already 16 from ``tre_0001`` and
comfortably fits ``payment_in``'s 10 characters). No explicit entry is
added to ``TreasuryService._SIGN`` — that dict only ever lists kinds
needing a **negative** sign; ``balances()``'s own ``case()`` already
defaults every kind absent from that list to a positive sign, which is
the correct behavior for a payment inflow. (``treasury/service.py`` does
add an explicit, self-documenting positive entry anyway — see that
file's own comment — purely for readability, not because the behavior
needs it.)

A future payment-side outflow (e.g. a refund posting, F6 Task 13) will
need its own symmetric ``payment_out`` kind — intentionally **not** added
here, since nothing in this migration's own scope writes one yet and an
unused CHECK value would be undetectable dead schema until that task
lands with its own test coverage.

``downgrade()`` narrows the CHECK back to the five original values — safe
only if no row has ever used ``payment_in`` by then, same caveat as every
other CHECK-narrowing downgrade in this module (e.g. ``tre_0007``'s
``kind`` downgrade).

Revision ID: tre_0010
Revises: tre_0009
Create Date: 2026-12-23
"""

from collections.abc import Sequence

from alembic import op

revision: str = "tre_0010"
down_revision: str | None = "tre_0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_KINDS = "'transfer_out', 'transfer_in', 'correction_in', 'correction_out', 'opening'"
_NEW_KINDS = f"{_OLD_KINDS}, 'payment_in'"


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
