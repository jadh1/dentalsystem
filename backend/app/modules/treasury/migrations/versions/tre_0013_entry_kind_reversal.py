"""treasury: widen ``TreasuryEntry.kind`` CHECK to add ``reversal_out``/
``reversal_in`` (financial architecture program, F6, Task 18 —
``SettlementService.reverse_settlement``).

``reverse_settlement`` posts exactly two new legs per reversal: a
confirmed outflow from the settlement's own ``bank_account_id`` (undoing
the original ``bank_net`` deposit) and a pending inflow into the
settlement's own ``card_clearing_account_id`` (the one and only place
the reopened money — ``B_remaining + fee_to_reverse`` — is represented;
see ``settlement.py``'s own module docstring for the full equation and
why this is a *new* balance-adding fact rather than a sign-flipped
mirror of anything already posted).

Neither existing ``settlement_out``/``settlement_in`` fits: those name
``confirm_settlement``'s own two account-side legs, and reusing them for
a *reversal* of a settlement would make `source_type`/`kind` disagree
about which operation actually produced the row (the existing
``settlement_out``/``settlement_in`` rows must stay a settlement's own
original confirmation forever, for the same audit-trail reason
``tre_0011`` gives for not reusing ``correction_out`` for a refund).
Following the established ``{noun}_{direction}`` convention
(``transfer_out``/``in``, ``correction_out``/``in``, ``payment_out``/
``in``, ``settlement_out``/``in``), the noun here is ``reversal``:
``reversal_out`` (12 chars) / ``reversal_in`` (11 chars), both well
under ``kind``'s existing ``String(16)`` — no column-width change
needed, same as every prior widening of this CHECK.

``reversal_out`` is a genuine, load-bearing addition to
``TreasuryService._SIGN`` (negative — an outflow from the bank account),
the same way ``payment_out``/``settlement_out`` were: ``balances()``'s
own ``case()`` defaults any kind absent from the negative list to
``+1``, so an omitted outflow kind would be summed as a positive inflow.
``reversal_in`` is only a documentation entry, like ``payment_in``/
``settlement_in`` before it — ``case()``'s default already produces the
correct ``+1`` for any kind not listed as negative.

``downgrade()`` narrows the CHECK back to ``tre_0012``'s nine values —
safe only if no row has ever used either new value by then, the same
caveat as every other CHECK-narrowing downgrade in this module.

Revision ID: tre_0013
Revises: tre_0012
Create Date: 2026-12-23
"""

from collections.abc import Sequence

from alembic import op

revision: str = "tre_0013"
down_revision: str | None = "tre_0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_KINDS = (
    "'transfer_out', 'transfer_in', 'correction_in', 'correction_out', 'opening', "
    "'payment_in', 'payment_out', 'settlement_out', 'settlement_in'"
)
_NEW_KINDS = f"{_OLD_KINDS}, 'reversal_out', 'reversal_in'"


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
