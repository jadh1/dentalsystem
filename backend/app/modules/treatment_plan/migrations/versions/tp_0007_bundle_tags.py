"""treatment_plan: bundle provenance tags on planned_treatment_items
(GitHub #50, DF-49 · B10).

Additive, nullable columns tagging a plan item as produced by one "add
bundle" call (`bundle_instance_id`, a fresh uuid4 per call — not a FK,
groups sibling items) plus informational-only provenance (`bundle_id`,
SET NULL if the bundle definition is later deleted; `bundle_name_snapshot`,
frozen at add-time). Never read by completion/session/reversal logic —
each member stays an ordinary PlannedTreatmentItem.

Revision ID: tp_0007
Revises: tp_0006
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "tp_0007"
down_revision: str | None = "tp_0006"
branch_labels: str | Sequence[str] | None = None
# treatment_bundles is created by catalog's cat_0009 — same shape as
# budget's bud_0009_bundle_tags.py depends_on for the identical FK.
depends_on: str | Sequence[str] | None = ("cat_0009",)


def upgrade() -> None:
    op.add_column(
        "planned_treatment_items", sa.Column("bundle_instance_id", sa.UUID(), nullable=True)
    )
    op.add_column("planned_treatment_items", sa.Column("bundle_id", sa.UUID(), nullable=True))
    op.add_column(
        "planned_treatment_items",
        sa.Column("bundle_name_snapshot", postgresql.JSONB(), nullable=True),
    )
    op.create_foreign_key(
        "fk_planned_treatment_items_bundle_id",
        "planned_treatment_items",
        "treatment_bundles",
        ["bundle_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "idx_planned_items_bundle_instance", "planned_treatment_items", ["bundle_instance_id"]
    )


def downgrade() -> None:
    op.drop_index("idx_planned_items_bundle_instance", table_name="planned_treatment_items")
    op.drop_constraint(
        "fk_planned_treatment_items_bundle_id", "planned_treatment_items", type_="foreignkey"
    )
    op.drop_column("planned_treatment_items", "bundle_name_snapshot")
    op.drop_column("planned_treatment_items", "bundle_id")
    op.drop_column("planned_treatment_items", "bundle_instance_id")
