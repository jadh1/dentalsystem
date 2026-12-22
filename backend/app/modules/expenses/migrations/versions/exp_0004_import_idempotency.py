"""expenses: idempotency key + partial unique index (GitHub #192).

A lost-response retry of a CSV import commit could create a second,
independent batch of Expense rows with no provenance tying them to the
original attempt — this adds the caller-supplied, per-row-derived
``idempotency_key`` and the per-clinic partial unique index that makes
``ExpenseService.bulk_create`` retry-safe, same shape as payments'
``pay_0005``.

Revision ID: exp_0004
Revises: exp_0003
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "exp_0004"
down_revision: str | None = "exp_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("expenses", sa.Column("idempotency_key", sa.String(length=100), nullable=True))
    op.create_index(
        "uq_expenses_clinic_idempotency",
        "expenses",
        ["clinic_id", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_expenses_clinic_idempotency", table_name="expenses")
    op.drop_column("expenses", "idempotency_key")
