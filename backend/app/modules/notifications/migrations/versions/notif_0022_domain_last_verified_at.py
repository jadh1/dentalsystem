"""notifications: last_verified_at on organization_email_domains (GitHub
#101, DF-100).

``last_checked_at`` conflates "we last made contact with Resend about
this domain" with "we last obtained genuine evidence it is verified" --
a status-free provider response or an unrelated metadata-only webhook
event renews ``last_checked_at`` with no new evidence at all, letting a
stale ``verified`` status pass the send-time freshness check on the
strength of a contact that proved nothing.

Additive, nullable timestamp -- zero behavior change for every existing
row until the application code (this same GitHub issue's fix) starts
writing it only when a write genuinely observes ``status == "verified"``
from Resend, and the send-time freshness check in
``core/email/service.py`` switches from reading ``last_checked_at`` to
reading this column.

Revision ID: notif_0022
Revises: notif_0021
Create Date: 2026-12-19
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "notif_0022"
down_revision: str | None = "notif_0021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "organization_email_domains",
        sa.Column("last_verified_at", sa.DateTime(timezone=True), nullable=True),
    )
    # Every existing row currently *reported* as "verified" was, by
    # definition, verified as of its own last_checked_at -- backfilling
    # this preserves today's effective send-eligibility exactly; a row
    # that is not "verified" has no verification evidence to backfill.
    op.execute(
        """
        UPDATE organization_email_domains
        SET last_verified_at = last_checked_at
        WHERE status = 'verified' AND last_checked_at IS NOT NULL
        """
    )


def downgrade() -> None:
    op.drop_column("organization_email_domains", "last_verified_at")
