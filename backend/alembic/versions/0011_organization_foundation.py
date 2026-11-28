"""core: Organization/Department foundation (Phase 2, Batch 2).

Introduces ``Organization`` as the authoritative commercial/administrative
tenant above ``Clinic`` (a physical location), and ``Department`` as an
optional, location-scoped grouping of staff. Additive and backfilled —
every existing ``Clinic`` gets its own auto-created ``Organization`` (a
1:1 starting point, matching "a single-location organization must work
without unnecessary configuration"); no existing table's own meaning
changes, no existing data is deleted or reinterpreted.

Sequenced in three steps within one migration (safe for the current,
pre-production data volume; the same three-step shape — add nullable,
backfill, enforce NOT NULL — is what a live-data-safe rollout would also
use, just split across separate deploys):
1. Create ``organizations`` and ``departments``; add ``clinics.organization_id``
   (nullable) and ``clinic_memberships.department_id`` (nullable, stays
   nullable permanently — departments are optional by design).
2. Backfill: one ``Organization`` row per existing ``Clinic``, named
   after it, linked 1:1.
3. Enforce ``clinics.organization_id NOT NULL`` — now safe, every row has
   one.

Revision ID: 0011
Revises: 0010
Create Date: 2026-11-25
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "organizations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id"),
    )

    op.create_table(
        "departments",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("clinic_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["clinic_id"], ["clinics.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("clinic_id", "name", name="uq_departments_clinic_name"),
    )
    op.create_index("ix_departments_clinic_id", "departments", ["clinic_id"])

    op.add_column(
        "clinics", sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=True)
    )
    op.create_index("ix_clinics_organization_id", "clinics", ["organization_id"])
    op.create_foreign_key(
        "fk_clinics_organization_id",
        "clinics",
        "organizations",
        ["organization_id"],
        ["id"],
        ondelete="RESTRICT",
    )

    op.add_column(
        "clinic_memberships",
        sa.Column("department_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_index("ix_clinic_memberships_department_id", "clinic_memberships", ["department_id"])
    op.create_foreign_key(
        "fk_clinic_memberships_department_id",
        "clinic_memberships",
        "departments",
        ["department_id"],
        ["id"],
        ondelete="SET NULL",
    )

    # Backfill: one Organization per existing Clinic, linked 1:1. Uses the
    # clinic's own name — an administrator can rename the Organization
    # independently afterward; this is a starting point, not a permanent
    # pairing (a future "add a second location to this organization" flow
    # would link an existing Clinic's organization_id to another Clinic's
    # Organization instead of creating a new one for it).
    op.execute(
        """
        INSERT INTO organizations (id, name, created_at, updated_at)
        SELECT gen_random_uuid(), name, now(), now()
        FROM clinics
        WHERE organization_id IS NULL
        """
    )
    # Pair each clinic to the organization just created from it, matching
    # by name + absence of an existing link. Safe because this migration
    # is the only writer of brand-new, not-yet-linked clinics at this
    # point in the upgrade.
    op.execute(
        """
        UPDATE clinics
        SET organization_id = organizations.id
        FROM organizations
        WHERE clinics.organization_id IS NULL
          AND organizations.name = clinics.name
        """
    )

    op.alter_column("clinics", "organization_id", nullable=False)


def downgrade() -> None:
    op.drop_constraint(
        "fk_clinic_memberships_department_id", "clinic_memberships", type_="foreignkey"
    )
    op.drop_index("ix_clinic_memberships_department_id", table_name="clinic_memberships")
    op.drop_column("clinic_memberships", "department_id")

    op.drop_constraint("fk_clinics_organization_id", "clinics", type_="foreignkey")
    op.drop_index("ix_clinics_organization_id", table_name="clinics")
    op.drop_column("clinics", "organization_id")

    op.drop_index("ix_departments_clinic_id", table_name="departments")
    op.drop_table("departments")
    op.drop_table("organizations")
