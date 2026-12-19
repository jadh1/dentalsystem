"""calendar_sync: split connection time from last successful appointment sync.

GitHub #110 (DF-109): `complete_connect`'s OAuth success path used to stamp
the same `last_synced_at` column `_dispatch_one` stamps on a real
appointment write, so a staff member simply reconnecting (zero
appointments synced since) made the integration-health card look like
recent, working sync activity. `last_connected_at` is additive and
nullable — every existing row gets NULL (no historical connect timestamp
is recoverable), which only means "unknown" until the next reconnect.

Revision ID: calsync_0003
Revises: calsync_0002
Create Date: 2026-12-19
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "calsync_0003"
down_revision: str | None = "calsync_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "calendar_connections",
        sa.Column("last_connected_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("calendar_connections", "last_connected_at")
