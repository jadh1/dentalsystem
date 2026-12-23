"""notifications: patient opt-in for the shared Dentisflow WhatsApp sender
(GitHub #389, approved 2026-12-23).

Deliberately opt-IN (default false), unlike the existing opt-OUT
``whatsapp_enabled`` (default true) — a shared, multi-clinic number is a
materially more privacy-sensitive channel than a clinic's own dedicated
number, so a missing/false row here means NOT reachable via the shared
sender, independent of ``whatsapp_enabled``. Every pre-existing row
defaults to false on this new column — no patient is silently enrolled.

Revision ID: notif_0027
Revises: notif_0026
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "notif_0027"
down_revision: str | None = "notif_0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "notification_preferences",
        sa.Column(
            "whatsapp_shared_sender_opt_in",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.add_column(
        "notification_preferences",
        sa.Column("whatsapp_shared_sender_opt_in_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("notification_preferences", "whatsapp_shared_sender_opt_in_at")
    op.drop_column("notification_preferences", "whatsapp_shared_sender_opt_in")
