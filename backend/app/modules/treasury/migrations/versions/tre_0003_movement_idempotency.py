"""treasury: idempotency key + partial unique index (GitHub #193).

A lost-response retry of a transfer or correction could post the same
movement twice — no stable identifier tied a retried request to the
original one. Adds the caller-supplied ``idempotency_key`` and the
per-clinic partial unique index that makes ``TreasuryService.transfer``/
``.correct`` retry-safe, same shape as payments' ``pay_0005``.

Revision ID: tre_0003
Revises: tre_0002
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "tre_0003"
down_revision: str | None = "tre_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "treasury_entries", sa.Column("idempotency_key", sa.String(length=100), nullable=True)
    )
    op.create_index(
        "uq_treasury_entries_clinic_idempotency",
        "treasury_entries",
        ["clinic_id", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_treasury_entries_clinic_idempotency", table_name="treasury_entries")
    op.drop_column("treasury_entries", "idempotency_key")
