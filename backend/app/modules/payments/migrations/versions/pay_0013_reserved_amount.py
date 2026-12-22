"""payments: Payment gains reserved_amount (GitHub #182).

Additive, non-null, defaulted column. An ordinary direct refund
(``refund_payment``) only ever capped itself against ``already_refunded``
summed from real ``Refund`` rows — it had no way to know that another
module (billing, via a ``pending`` credit-note settlement portion) had
already earmarked part of this same payment's native balance for a
refund that hasn't executed yet. A direct refund could consume that
headroom first, after which the pending portion's own execution fails
against a payment that no longer has room for it, stranding it forever
(it cannot be un-pended — no cancellation path exists).

``reserved_amount`` is a payments-owned column (ADR 0010: payments must
never import billing) that billing writes into via the ``Payment`` row
it already loads — no new cross-module import needed. ``refund_payment``
reads its own column to fold reservations into its existing cap check.

Revision ID: pay_0013
Revises: pay_0012
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "pay_0013"
down_revision: str | None = "pay_0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "payments",
        sa.Column(
            "reserved_amount",
            sa.Numeric(13, 3),
            nullable=False,
            server_default="0",
        ),
    )
    op.create_check_constraint(
        "ck_payments_reserved_amount_non_negative",
        "payments",
        "reserved_amount >= 0",
    )


def downgrade() -> None:
    op.drop_constraint("ck_payments_reserved_amount_non_negative", "payments", type_="check")
    op.drop_column("payments", "reserved_amount")
