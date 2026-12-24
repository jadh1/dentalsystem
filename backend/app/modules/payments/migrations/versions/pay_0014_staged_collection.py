"""payments: staged_collections table (F6 Task 16).

A bank_transfer/direct_debit payment can no longer be recorded as a
confirmed Payment directly — it must first be "claimed" as pending via
this table (``staged_collection.claim()``), then separately confirmed
once the money is actually verified received
(``workflow.record_payment(pending_collection_id=...)``), or cancelled
(``staged_collection.cancel()``) if the transfer never arrives.

This module's own existing targets (clinics, patients, users,
payments) are all cross-module except clinics/users (core tables).
**Correction (#507, CI repair 2026-12-24): the claim above that no new
``depends_on`` was needed was wrong** -- it conflated manifest.depends
(gates imports/installability) with Alembic's own depends_on (orders
branch execution); patient_id below is a real FK into patients.id and
nothing else in this revision's own chain orders it after patients'.

Revision ID: pay_0014
Revises: pay_0013
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "pay_0014"
down_revision: str | None = "pay_0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = ("pat_0003",)


def upgrade() -> None:
    op.create_table(
        "staged_collections",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("clinic_id", sa.UUID(), nullable=False),
        sa.Column("patient_id", sa.UUID(), nullable=False),
        sa.Column("method", sa.String(length=30), nullable=False),
        sa.Column("amount", sa.Numeric(13, 3), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("allocations", sa.dialects.postgresql.JSONB(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("claimed_by", sa.UUID(), nullable=False),
        sa.Column("confirmed_payment_id", sa.UUID(), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_by", sa.UUID(), nullable=True),
        sa.Column("idempotency_key", sa.String(length=100), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["clinic_id"], ["clinics.id"]),
        sa.ForeignKeyConstraint(["patient_id"], ["patients.id"]),
        sa.ForeignKeyConstraint(["claimed_by"], ["users.id"]),
        sa.ForeignKeyConstraint(["cancelled_by"], ["users.id"]),
        sa.ForeignKeyConstraint(["confirmed_payment_id"], ["payments.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("amount > 0", name="ck_staged_collections_amount_positive"),
        sa.CheckConstraint(
            "method IN ('bank_transfer', 'direct_debit')",
            name="ck_staged_collections_method",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'confirmed', 'cancelled')",
            name="ck_staged_collections_status",
        ),
    )
    op.create_index(
        "idx_staged_collections_clinic_patient", "staged_collections", ["clinic_id", "patient_id"]
    )
    op.create_index(
        "idx_staged_collections_clinic_status", "staged_collections", ["clinic_id", "status"]
    )
    op.create_index(
        "uq_staged_collections_clinic_idempotency",
        "staged_collections",
        ["clinic_id", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_staged_collections_clinic_idempotency", table_name="staged_collections")
    op.drop_index("idx_staged_collections_clinic_status", table_name="staged_collections")
    op.drop_index("idx_staged_collections_clinic_patient", table_name="staged_collections")
    op.drop_table("staged_collections")
