"""billing: credit_note_settlement_portions (FIN-06, financial
architecture program F5, §5).

A credit note now settles via one or more typed portions (reduction /
refund / credit / reapplication / pending), summing exactly to the
credit note's own total. Two caps are enforced at the service layer,
not here: Σ every credit note's total against one invoice never
exceeds that invoice's original gross total (already enforced
elsewhere, unrelated to this table); Σ refund/pending portions across
every credit note against one invoice never exceeds Σ actual payments
collected against it.

FKs into ``payments`` (``payments.id``, ``refunds.id``) — both created
in ``pay_0001`` — so this migration depends on that revision, same
convention as bil_0004's own ``invoice_payments`` table.

Revision ID: bil_0011
Revises: bil_0010
Create Date: 2026-12-17
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "bil_0011"
down_revision: str | None = "bil_0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = ("pay_0001",)


def upgrade() -> None:
    op.create_table(
        "credit_note_settlement_portions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("clinic_id", sa.UUID(), nullable=False),
        sa.Column("credit_note_id", sa.UUID(), nullable=False),
        sa.Column("settlement_type", sa.String(20), nullable=False),
        sa.Column("amount", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("payment_id", sa.UUID(), nullable=True),
        sa.Column("refund_id", sa.UUID(), nullable=True),
        sa.Column("disbursement_currency", sa.String(3), nullable=True),
        sa.Column("disbursement_amount", sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column("disbursement_fx_rate_applied", sa.Numeric(precision=18, scale=6), nullable=True),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("executed_by", sa.UUID(), nullable=True),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["clinic_id"], ["clinics.id"]),
        sa.ForeignKeyConstraint(["credit_note_id"], ["invoices.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["payment_id"], ["payments.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["refund_id"], ["refunds.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.ForeignKeyConstraint(["executed_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("amount > 0", name="ck_settlement_amount_positive"),
        sa.CheckConstraint(
            "settlement_type IN ('reduction', 'refund', 'credit', 'reapplication', 'pending')",
            name="ck_settlement_type_valid",
        ),
        sa.CheckConstraint("status IN ('pending', 'executed')", name="ck_settlement_status_valid"),
        sa.CheckConstraint(
            "(settlement_type NOT IN ('refund', 'pending')) OR (payment_id IS NOT NULL)",
            name="ck_settlement_refund_needs_payment",
        ),
        sa.CheckConstraint(
            "settlement_type = 'pending' OR status = 'executed'",
            name="ck_settlement_pending_status_consistency",
        ),
    )
    op.create_index(
        "idx_settlement_clinic_credit_note",
        "credit_note_settlement_portions",
        ["clinic_id", "credit_note_id"],
    )
    op.create_index("idx_settlement_payment", "credit_note_settlement_portions", ["payment_id"])


def downgrade() -> None:
    op.drop_index("idx_settlement_payment", table_name="credit_note_settlement_portions")
    op.drop_index("idx_settlement_clinic_credit_note", table_name="credit_note_settlement_portions")
    op.drop_table("credit_note_settlement_portions")
