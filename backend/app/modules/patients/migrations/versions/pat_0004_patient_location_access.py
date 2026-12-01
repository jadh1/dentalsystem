"""patients: PatientLocationAccess grant table + denormalized organization_id.

Phase 4 Batch 3 of the approved organization/location roadmap
(``BASE_SYSTEM_PHASE2_FOUNDATION.md``): the only new authorization
primitive for controlled cross-location patient sharing. Additive —
one new table, one new nullable column on ``patients`` — touches no
other ``clinic_id``-scoped table's schema.

``depends_on = ("0011",)``: ``patients.organization_id`` FKs into
``organizations.id``, created by core migration ``0011``, which is not
otherwise an ancestor of this branch (``pat_0001`` forked from core
``0001``, long before ``0011`` existed) — without this edge, Alembic's
topological sort has no reason to run ``0011`` before this migration.
No "downgrade drags me" risk from this edge (unlike the reverted
``activity_journal`` attempt, see that module's ``ajr_0001`` comment):
``patients`` is ``removable: False`` with no uninstall round-trip to
desync.

Revision ID: pat_0004
Revises: pat_0003
Create Date: 2026-11-29

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "pat_0004"
down_revision: str | None = "pat_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = ("0011",)


def upgrade() -> None:
    op.add_column(
        "patients",
        sa.Column("organization_id", sa.UUID(), nullable=True),
    )
    op.create_foreign_key(
        "fk_patients_organization_id",
        "patients",
        "organizations",
        ["organization_id"],
        ["id"],
    )
    op.create_index(
        "ix_patients_organization_id", "patients", ["organization_id"]
    )
    # Backfill existing rows from the patient's own clinic — denormalized
    # at write time going forward (PatientService.create), computed once
    # here for everything that already exists.
    op.execute(
        sa.text(
            "UPDATE patients SET organization_id = clinics.organization_id "
            "FROM clinics WHERE patients.clinic_id = clinics.id "
            "AND patients.organization_id IS NULL"
        )
    )

    op.create_table(
        "patient_location_access",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("patient_id", sa.UUID(), nullable=False),
        sa.Column("clinic_id", sa.UUID(), nullable=False),
        sa.Column("granted_by_user_id", sa.UUID(), nullable=False),
        sa.Column(
            "granted_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("scope", sa.String(length=20), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_by_user_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["patient_id"], ["patients.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["clinic_id"], ["clinics.id"]),
        sa.ForeignKeyConstraint(["granted_by_user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["revoked_by_user_id"], ["users.id"]),
    )
    op.create_index(
        "ix_patient_location_access_patient_id", "patient_location_access", ["patient_id"]
    )
    op.create_index(
        "ix_patient_location_access_clinic_id", "patient_location_access", ["clinic_id"]
    )
    # Partial unique index: at most one ACTIVE grant per (patient, clinic)
    # at a time. Unlimited historical (revoked) rows accumulate as the
    # audit trail. Postgres never treats two NULLs as equal, so a plain
    # unique constraint on (patient_id, clinic_id, revoked_at) would not
    # actually prevent two simultaneous active rows — this must be a
    # partial index with an explicit predicate, same shape as gdpr's
    # ix_retention_policies_clinic_category_active backstop.
    op.create_index(
        "ix_patient_location_access_active",
        "patient_location_access",
        ["patient_id", "clinic_id"],
        unique=True,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_patient_location_access_active", table_name="patient_location_access")
    op.drop_index(
        "ix_patient_location_access_clinic_id", table_name="patient_location_access"
    )
    op.drop_index(
        "ix_patient_location_access_patient_id", table_name="patient_location_access"
    )
    op.drop_table("patient_location_access")
    op.drop_index("ix_patients_organization_id", table_name="patients")
    op.drop_constraint("fk_patients_organization_id", "patients", type_="foreignkey")
    op.drop_column("patients", "organization_id")
