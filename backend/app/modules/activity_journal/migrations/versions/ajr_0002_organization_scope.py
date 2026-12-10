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
# Adds a cross-branch FK to organizations.id — depends_on forces the core
# migration that creates that table to run first on a fresh database.
# Without this, `alembic upgrade heads` can interleave activity_journal's
# branch ahead of core's and fail with "relation organizations does not
# exist" (confirmed reproducible on a fresh DB; found during the platform
# administration foundation's Stage 5 verification, 2026-12-10 — unrelated
# to that work itself, fixed here as its own root-cause repair).
depends_on = "0011"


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
