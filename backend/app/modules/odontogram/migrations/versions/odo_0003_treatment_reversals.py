"""odontogram: add treatment_reversals (FIN-13, financial architecture
program F3/§4).

Audit trail for a treatment's financial reversal — who, when, why.
The treatment itself is never deleted (``Treatment.status`` moves to
``reversed``); the actual compensating rows live in payments/billing's
own tables (found by querying their side for this ``treatment_id``),
not pointed at from here, since odontogram does not depend on either
module (ADR 0010).

``uq_treatment_reversal_treatment`` enforces exactly-once per
treatment.

Revision ID: odo_0003
Revises: odo_0002
Create Date: 2026-12-17
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "odo_0003"
down_revision: str | None = "odo_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "treatment_reversals",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("clinic_id", sa.UUID(), nullable=False),
        sa.Column("treatment_id", sa.UUID(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("authorized_by", sa.UUID(), nullable=False),
        sa.Column("reversed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["authorized_by"], ["users.id"]),
        sa.ForeignKeyConstraint(["clinic_id"], ["clinics.id"]),
        sa.ForeignKeyConstraint(["treatment_id"], ["treatments.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("treatment_id", name="uq_treatment_reversal_treatment"),
    )
    op.create_index("idx_treatment_reversals_clinic", "treatment_reversals", ["clinic_id"])
    op.create_index(
        op.f("ix_treatment_reversals_treatment_id"),
        "treatment_reversals",
        ["treatment_id"],
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_treatment_reversals_treatment_id"), table_name="treatment_reversals")
    op.drop_index("idx_treatment_reversals_clinic", table_name="treatment_reversals")
    op.drop_table("treatment_reversals")
