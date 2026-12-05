"""core — add auth_rate_limit_counters table.

Cross-replica rate-limiter fix (Q.25.4/Q.27,
docs/technical/cross-replica-architecture-investigation.md finding #3).
One row per rate-limit key (login/register/password-reset/email-verify
endpoints), fixed-window semantics — see
``app/core/auth/rate_limit_storage.py``. Replaces the in-process
``slowapi`` MemoryStorage default, which let each replica count hits
independently.

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "auth_rate_limit_counters",
        sa.Column("key", sa.Text(), primary_key=True),
        sa.Column("count", sa.Integer(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    # Scanned by nothing today (lookups are always by the PK `key`), but a
    # future sweep/cleanup job for long-expired rows would need this.
    op.create_index(
        "ix_auth_rate_limit_counters_expires_at",
        "auth_rate_limit_counters",
        ["expires_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_auth_rate_limit_counters_expires_at", table_name="auth_rate_limit_counters")
    op.drop_table("auth_rate_limit_counters")
