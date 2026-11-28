"""notifications: audit columns for resolving a needs_manual_review row.

Bug A2's closure pass: an administrator resolving an ambiguous
('needs_manual_review') send must leave an auditable trail of who decided
what, and when — not just a silent status flip. Three nullable,
additive columns on ``communication_messages``; no backfill needed (every
existing row simply has all three NULL, meaning "never manually
resolved", which is true for all of them).

Revision ID: notif_0009
Revises: notif_0008
Create Date: 2026-11-25
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "notif_0009"
down_revision: str | None = "notif_0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "communication_messages",
        sa.Column("resolved_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "communication_messages",
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "communication_messages",
        sa.Column("resolution_action", sa.String(length=30), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("communication_messages", "resolution_action")
    op.drop_column("communication_messages", "resolved_at")
    op.drop_column("communication_messages", "resolved_by_user_id")
