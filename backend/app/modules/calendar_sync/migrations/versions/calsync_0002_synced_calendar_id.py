"""calendar_sync: track which external calendar an event was synced to.

Phase 2 closure (calendar-selection-change gap): ``synced_calendar_id`` is
nullable and additive — every existing row gets NULL, meaning "unknown
historical calendar", which only disables the new reconciliation check
for events created before this migration (treated as if the calendar
never changed, the existing — not incorrect — behavior) until the next
time that mapping is created fresh.

Revision ID: calsync_0002
Revises: calsync_0001
Create Date: 2026-11-25
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "calsync_0002"
down_revision: str | None = "calsync_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "calendar_event_mappings",
        sa.Column("synced_calendar_id", sa.String(length=255), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("calendar_event_mappings", "synced_calendar_id")
