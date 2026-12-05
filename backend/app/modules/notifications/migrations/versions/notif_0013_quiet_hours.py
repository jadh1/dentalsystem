"""notifications: per-clinic quiet-hours window.

One shared window across every channel (not a distinct window per
channel) — the point is "don't disturb patients outside these hours",
which doesn't change by wire. Additive, non-nullable JSONB column with
a server default on ``clinic_notification_settings``, disabled by
default so existing clinics are unaffected until an admin turns it on.

Revision ID: notif_0013
Revises: notif_0012
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "notif_0013"
down_revision: str | None = "notif_0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "clinic_notification_settings",
        sa.Column(
            "quiet_hours",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default='{"enabled": false, "start": "21:00", "end": "08:00"}',
        ),
    )


def downgrade() -> None:
    op.drop_column("clinic_notification_settings", "quiet_hours")
