"""notifications: per-clinic email daily rate limit.

Generalizes the existing ``sms_daily_limit`` cost guard to email as a
defense-in-depth measure (not a cost guard — email is flat-rate). One
additive, non-nullable column with a server default on
``clinic_notification_settings``: ``0`` means unlimited, the opposite
sentinel from ``sms_daily_limit``'s ``0`` (blocked), since email has
never been capped and a silent new default cap would be a behavior
change nobody asked for.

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
        sa.Column(
            "email_daily_limit",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )


def downgrade() -> None:
    op.drop_column("clinic_notification_settings", "email_daily_limit")
