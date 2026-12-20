"""Document archive provenance.

GitHub #66 (DF-65): ``documents.status`` alone can't tell "archived by
the patient-archive cascade" apart from "archived independently, on its
own" — so restoring a patient blindly reactivated every archived
document for that patient, including ones a staff member deliberately
deleted *before* the patient was ever archived.

Adds ``archived_via_patient_cascade`` (nullable bool):

- ``True``  — archived by ``PatientService.archive`` / ``patient.archived``
- ``False`` — archived independently (``DELETE /documents/{id}``)
- ``NULL``  — archived before this column existed; provenance is
  genuinely unknown, so it is never auto-restored either (no speculative
  bulk restoration of legacy rows — see ``media/service.py``'s
  ``unarchive_patient_documents``).

No backfill: every row that already has ``status='archived'`` stays
``NULL`` (unknown), preserving its archived state rather than guessing.

Revision ID: med_0003
Revises: med_0002
Create Date: 2026-12-19

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "med_0003"
down_revision: str | None = "med_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "documents",
        sa.Column("archived_via_patient_cascade", sa.Boolean(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("documents", "archived_via_patient_cascade")
