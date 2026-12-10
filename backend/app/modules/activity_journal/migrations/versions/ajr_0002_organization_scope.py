"""ajr_0002_organization_scope — allow org-level journal entries.

Organization-level config-change events (e.g.
``organization.settings_updated``, added by the date/time architecture
program) have no clinic to attach to. ``clinic_id`` becomes nullable and
a new nullable ``organization_id`` FK is added; exactly one of the two
must be set (``ck_activity_journal_scope``). Every existing row is
clinic-scoped, so the column flip is safe with no backfill needed.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from alembic import op

revision = "ajr_0002"
down_revision = "ajr_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("activity_journal_entries", "clinic_id", nullable=True)
    op.add_column(
        "activity_journal_entries",
        sa.Column(
            "organization_id", UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=True
        ),
    )
    op.create_index(
        "ix_activity_journal_entries_organization_id",
        "activity_journal_entries",
        ["organization_id"],
    )
    op.create_check_constraint(
        "ck_activity_journal_scope",
        "activity_journal_entries",
        "(clinic_id IS NOT NULL) <> (organization_id IS NOT NULL)",
    )


def downgrade() -> None:
    # Known limitation: if any organization-scoped row exists (clinic_id
    # NULL), re-enforcing NOT NULL below fails — matching this module's
    # append-only design (rows are never backfilled/rewritten on downgrade).
    op.drop_constraint("ck_activity_journal_scope", "activity_journal_entries", type_="check")
    op.drop_index(
        "ix_activity_journal_entries_organization_id", table_name="activity_journal_entries"
    )
    op.drop_column("activity_journal_entries", "organization_id")
    op.alter_column("activity_journal_entries", "clinic_id", nullable=False)
