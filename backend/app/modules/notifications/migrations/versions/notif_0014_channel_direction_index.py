"""notifications: composite index for per-channel, per-direction recent-row lookups.

Added for whatsapp_kapso's Phase 2 connection-readiness mechanism
(``readiness.py``), which queries the most recent outbound rows and the
most recent inbound row for one clinic+channel+direction, ordered by
``created_at``. Without this index those queries only had
``idx_communication_messages_clinic`` (clinic_id alone) to narrow on,
meaning a clinic with heavy traffic on OTHER channels (email, SMS) would
require scanning past many non-matching rows before accumulating a
``LIMIT`` worth of whatsapp/outbound (or whatsapp/inbound) matches. This
index lets Postgres satisfy the filter + sort + limit directly. Purely
additive — no existing query's plan depends on this index being absent.

Revision ID: notif_0014
Revises: notif_0013
Create Date: 2026-12-09
"""

from collections.abc import Sequence

from alembic import op

revision: str = "notif_0014"
down_revision: str | None = "notif_0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "idx_communication_messages_channel_direction",
        "communication_messages",
        ["clinic_id", "channel", "direction", "created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "idx_communication_messages_channel_direction",
        table_name="communication_messages",
    )
