"""notifications: chronological ordering + tombstone for email_suppressions
(GitHub #93, DF-92).

Resend webhook events can arrive out of their own chronological order
(retries, provider-side delivery variance). The previous shape applied
every event in arrival order and hard-deleted the row on a "removed"
event, so an old, delayed event could reverse a newer decision, and a
lifted suppression retained no state to reject a later-arriving-but-
older event. ``last_event_at`` (the webhook's own ``svix-timestamp``,
not our receipt time) lets both ``_upsert_suppression``/
``_remove_suppression`` ignore any event older than what's already
recorded; ``active`` replaces the hard delete so a removal leaves a
tombstone instead of erasing history.

Revision ID: notif_0024
Revises: notif_0023
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "notif_0024"
down_revision: str | None = "notif_0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "email_suppressions",
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.add_column(
        "email_suppressions",
        sa.Column("last_event_at", sa.DateTime(timezone=True), nullable=True),
    )
    # Every pre-existing row was suppressed by definition (the hard-delete
    # path meant only active suppressions ever persisted) — backfill
    # last_event_at from created_at so the ordering check has a baseline
    # instead of treating every pre-existing row as "no prior event".
    op.execute(
        "UPDATE email_suppressions SET last_event_at = created_at WHERE last_event_at IS NULL"
    )


def downgrade() -> None:
    op.drop_column("email_suppressions", "last_event_at")
    op.drop_column("email_suppressions", "active")
