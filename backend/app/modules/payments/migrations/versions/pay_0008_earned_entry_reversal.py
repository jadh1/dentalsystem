"""payments: patient_earned_entries gains reverses_entry_id (FIN-13,
financial architecture program F3/§4).

A treatment reversal's compensating entry (negative amount) shares its
original's ``treatment_id`` and ``source_session_id`` — the two
idempotency guards that make a *normal* booking exclusive
(``uq_earned_treatment_session``, ``uq_earned_treatment_null_session``)
would otherwise reject it as a duplicate of the entry it's compensating
for. Both are narrowed to apply only to original entries
(``reverses_entry_id IS NULL``); a compensating entry falls outside
either guard, and "at most one compensating entry per original" is
enforced one layer up, by odontogram's own
``uq_treatment_reversal_treatment`` (exactly one reversal per
treatment, hence at most one compensating entry results from it).

``reverses_entry_id`` self-references this same table — no new
cross-module coupling.

Revision ID: pay_0008
Revises: pay_0007
Create Date: 2026-12-17
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "pay_0008"
down_revision: str | None = "pay_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "patient_earned_entries",
        sa.Column("reverses_entry_id", sa.UUID(), nullable=True),
    )
    op.create_foreign_key(
        "fk_patient_earned_entries_reverses_entry_id",
        "patient_earned_entries",
        "patient_earned_entries",
        ["reverses_entry_id"],
        ["id"],
    )

    op.drop_constraint("uq_earned_treatment_session", "patient_earned_entries", type_="unique")
    op.create_index(
        "uq_earned_treatment_session",
        "patient_earned_entries",
        ["treatment_id", "source_session_id"],
        unique=True,
        postgresql_where=sa.text("reverses_entry_id IS NULL"),
    )

    op.drop_index("uq_earned_treatment_null_session", table_name="patient_earned_entries")
    op.create_index(
        "uq_earned_treatment_null_session",
        "patient_earned_entries",
        ["treatment_id"],
        unique=True,
        postgresql_where=sa.text("source_session_id IS NULL AND reverses_entry_id IS NULL"),
    )

    # At most one compensating entry per original — defense in depth
    # against a redelivered `odontogram.treatment.reversed` event
    # inserting a second one. A plain (non-partial) unique index is
    # enough: Postgres treats every NULL as distinct in a unique index,
    # so the overwhelming majority of rows (reverses_entry_id IS NULL)
    # never collide with each other.
    op.create_index(
        "uq_earned_entry_reverses",
        "patient_earned_entries",
        ["reverses_entry_id"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_earned_entry_reverses", table_name="patient_earned_entries")
    op.drop_index("uq_earned_treatment_null_session", table_name="patient_earned_entries")
    op.create_index(
        "uq_earned_treatment_null_session",
        "patient_earned_entries",
        ["treatment_id"],
        unique=True,
        postgresql_where=sa.text("source_session_id IS NULL"),
    )

    op.drop_index("uq_earned_treatment_session", table_name="patient_earned_entries")
    op.create_unique_constraint(
        "uq_earned_treatment_session",
        "patient_earned_entries",
        ["treatment_id", "source_session_id"],
    )

    op.drop_constraint(
        "fk_patient_earned_entries_reverses_entry_id",
        "patient_earned_entries",
        type_="foreignkey",
    )
    op.drop_column("patient_earned_entries", "reverses_entry_id")
