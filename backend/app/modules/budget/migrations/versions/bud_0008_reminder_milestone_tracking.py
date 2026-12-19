"""budget: per-milestone reminder tracking columns.

GitHub #26 (DF-25/AUD-090): the automated 7d/14d budget reminder cron
gated eligibility on a rolling 5-day cooldown against
``last_reminder_sent_at`` alone, with no record of which milestone was
actually delivered. A budget reminded on day 7 became eligible again on
day 13 and received a second, duplicate 7-day reminder instead of the
intended 14-day one. ``reminder_7d_sent_at`` / ``reminder_14d_sent_at``
are set exactly once, the moment each milestone is delivered, and
replace the rolling-cooldown check entirely.

Revision ID: bud_0008
Revises: bud_0007
Create Date: 2026-12-19
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "bud_0008"
down_revision: str | None = "bud_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "budgets",
        sa.Column("reminder_7d_sent_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "budgets",
        sa.Column("reminder_14d_sent_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("budgets", "reminder_14d_sent_at")
    op.drop_column("budgets", "reminder_7d_sent_at")
