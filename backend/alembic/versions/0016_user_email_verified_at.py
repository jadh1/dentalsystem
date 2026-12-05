"""core — add users.email_verified_at column.

Phase 5 SUB-B "email verification lifecycle". Nullable, no default
value needed (NULL = unverified) — additive, no backfill required.
Existing accounts simply start unverified; nothing reads this column
as an access gate, so there is no behavior change for anyone until a
caller starts checking it.

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("email_verified_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("users", "email_verified_at")
