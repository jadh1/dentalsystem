"""patients: minimal PatientImportLog + history endpoint.

Append-only audit row for every non-dry-run CSV/XLSX patient-import
commit (patient-import-data-integrity plan, Task 8). Written in the
same transaction as the created Patient rows so a partial-batch
failure can never leave a log claiming N created while fewer than N
(or a different N) are actually visible in Patient — see
test_a_mid_batch_failure_rolls_back_both_patients_and_the_log_row in
tests/modules/patients/test_patient_csv_import.py.

Revision ID: pat_0006
Revises: pat_0005
Create Date: 2026-12-08

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "pat_0006"
down_revision: str | None = "pat_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "patient_import_logs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("clinic_id", sa.UUID(), nullable=False),
        sa.Column("source", sa.String(length=10), nullable=False),
        sa.Column("total_rows", sa.Integer(), nullable=False),
        sa.Column("created_count", sa.Integer(), nullable=False),
        sa.Column("skipped_count", sa.Integer(), nullable=False),
        sa.Column("error_count", sa.Integer(), nullable=False),
        sa.Column("performed_by_user_id", sa.UUID(), nullable=False),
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
        sa.ForeignKeyConstraint(["clinic_id"], ["clinics.id"]),
        sa.ForeignKeyConstraint(["performed_by_user_id"], ["users.id"]),
    )
    op.create_index(
        "ix_patient_import_logs_clinic_id",
        "patient_import_logs",
        ["clinic_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_patient_import_logs_clinic_id", table_name="patient_import_logs")
    op.drop_table("patient_import_logs")
