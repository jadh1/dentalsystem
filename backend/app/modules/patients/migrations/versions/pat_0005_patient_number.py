"""patients: immutable, backend-generated patient_number.

System-wide UI/UX repair program: the New Patient form's "ID document"
field was being used as if it doubled as a patient identifier, when it
is actually national_id (DNI/NIE/Passport) — a real but *optional,
legal* field, never an internal reference. This adds the actual
internal reference: ``patient_number`` (format ``P-000001``), allocated
once by PatientService.allocate_patient_number (row-locked per-clinic
counter in the new patient_sequences table — same concurrency-safe
shape as billing.InvoiceSeriesService.generate_number) and never
editable afterward.

Backfills every existing patient, ordered by created_at per clinic, so
no pre-existing row is left without one, and seeds each clinic's
patient_sequences.current_number to match — a patient created right
after this migration runs continues the real sequence rather than
restarting at 1 and colliding.

Revision ID: pat_0005
Revises: pat_0004
Create Date: 2026-12-06

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "pat_0005"
down_revision: str | None = "pat_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "patient_sequences",
        sa.Column("clinic_id", sa.UUID(), nullable=False),
        sa.Column("current_number", sa.Integer(), nullable=False, server_default="0"),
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
        sa.PrimaryKeyConstraint("clinic_id"),
        sa.ForeignKeyConstraint(["clinic_id"], ["clinics.id"]),
    )

    op.add_column("patients", sa.Column("patient_number", sa.String(length=20), nullable=True))

    # Backfill: per-clinic sequential order by created_at (ties broken by
    # id for a fully deterministic order). A single UPDATE...FROM a
    # window-function subquery — no per-row Python loop needed.
    op.execute(
        sa.text(
            """
            WITH numbered AS (
                SELECT
                    id,
                    ROW_NUMBER() OVER (
                        PARTITION BY clinic_id ORDER BY created_at, id
                    ) AS rn
                FROM patients
            )
            UPDATE patients
            SET patient_number = 'P-' || LPAD(numbered.rn::text, 6, '0')
            FROM numbered
            WHERE patients.id = numbered.id
            """
        )
    )

    # Seed each clinic's counter to the number of patients it already has,
    # so the next allocate_patient_number() call continues the sequence.
    op.execute(
        sa.text(
            """
            INSERT INTO patient_sequences (clinic_id, current_number)
            SELECT clinic_id, COUNT(*) FROM patients GROUP BY clinic_id
            ON CONFLICT (clinic_id) DO UPDATE SET current_number = EXCLUDED.current_number
            """
        )
    )

    op.create_index(
        "ix_patients_clinic_patient_number",
        "patients",
        ["clinic_id", "patient_number"],
        unique=True,
        postgresql_where=sa.text("patient_number IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_patients_clinic_patient_number", table_name="patients")
    op.drop_column("patients", "patient_number")
    op.drop_table("patient_sequences")
