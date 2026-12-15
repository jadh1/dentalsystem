"""notifications: is_test_send flag on communication_messages (Communications
Repair Program Stage 2).

Additive boolean, default ``false`` -- zero behavior change for every
existing row/caller. Set exclusively by
``NotificationGateway.enqueue_test_send``, never accepted from a request
body, so a template test-send can flow through the real outbox/dispatch
path (real retry, real idempotency, visible in the delivery log) while
being excluded from clinic/org email quota and from operational
delivery statistics.

Revision ID: notif_0021
Revises: notif_0020
Create Date: 2026-12-15
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "notif_0021"
down_revision: str | None = "notif_0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "communication_messages",
        sa.Column("is_test_send", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("communication_messages", "is_test_send")
