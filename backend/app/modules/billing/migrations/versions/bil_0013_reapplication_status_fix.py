"""billing: reapplication settlement portions are created pending, not
executed (FIN-06 follow-up, GitHub #17, DF-16).

A ``reapplication`` portion's actual "spend it against a future
invoice" effect has never been built — the row was still created with
``status='executed'`` because the CHECK constraint only let
``pending``-typed rows use ``status='pending'``. Widens the constraint
so ``reapplication`` can too, matching what it actually is: recorded,
not yet applied.

Revision ID: bil_0013
Revises: bil_0012
Create Date: 2026-12-18
"""

from collections.abc import Sequence

from alembic import op

revision: str = "bil_0013"
down_revision: str | None = "bil_0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint(
        "ck_settlement_pending_status_consistency",
        "credit_note_settlement_portions",
        type_="check",
    )
    op.create_check_constraint(
        "ck_settlement_pending_status_consistency",
        "credit_note_settlement_portions",
        "settlement_type IN ('pending', 'reapplication') OR status = 'executed'",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_settlement_pending_status_consistency",
        "credit_note_settlement_portions",
        type_="check",
    )
    op.create_check_constraint(
        "ck_settlement_pending_status_consistency",
        "credit_note_settlement_portions",
        "settlement_type = 'pending' OR status = 'executed'",
    )
