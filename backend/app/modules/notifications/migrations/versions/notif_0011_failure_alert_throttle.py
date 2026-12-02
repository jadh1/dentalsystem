"""notifications: throttle column for the email delivery-failure admin alert.

NOTIFICATION_FAILED is already published by the gateway on every failed
send with zero subscribers today — handlers.on_notification_failed
(this change's companion) becomes its first one, alerting a clinic's
admins when the email channel fails repeatedly. One nullable, additive
column on ``clinic_notification_settings``, mirroring
``verifactu_settings.last_rejected_alert_at`` exactly: no backfill
needed, every existing row simply has NULL, meaning "never alerted",
which is true for all of them.

Renumbered notif_0010 -> notif_0011 (and the following
email_daily_limit migration 0011 -> 0012) at merge time: this revision
and B35a-dep.multichannel's staff-push migration were both authored
independently against notif_0009 and both claimed "notif_0010" — this
one lost the slot since the other merged first.

Revision ID: notif_0011
Revises: notif_0010
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "notif_0011"
down_revision: str | None = "notif_0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "clinic_notification_settings",
        sa.Column("last_failure_alert_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("clinic_notification_settings", "last_failure_alert_at")
