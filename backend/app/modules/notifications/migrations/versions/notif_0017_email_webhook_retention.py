"""notifications: index to support the email_webhook_events retention
purge (SUB-A task 9).

Purely additive — an index on ``received_at`` for the purge query's own
``WHERE received_at < cutoff``, which otherwise has no index to use
besides the primary key. No destructive change.

Revision ID: notif_0017
Revises: notif_0016
Create Date: 2026-12-11
"""

from collections.abc import Sequence

from alembic import op

revision: str = "notif_0017"
down_revision: str | None = "notif_0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "idx_email_webhook_events_received_at",
        "email_webhook_events",
        ["received_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "idx_email_webhook_events_received_at",
        table_name="email_webhook_events",
    )
