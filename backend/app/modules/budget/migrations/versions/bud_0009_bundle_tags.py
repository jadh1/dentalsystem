"""budget: bundle provenance tags on budget_items (GitHub #50, DF-49 · B10).

Additive, nullable columns tagging a budget line as produced by one
"add bundle" call (`bundle_instance_id`, a fresh uuid4 per call — not a
FK, groups sibling lines) plus informational-only provenance
(`bundle_id`, SET NULL if the bundle definition is later deleted;
`bundle_name_snapshot`, frozen at add-time). Never read by discount or
invoicing math — each member stays an ordinary `BudgetItem` with its own
`discount_value`.

Revision ID: bud_0009
Revises: bud_0008
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "bud_0009"
down_revision: str | None = "bud_0008"
branch_labels: str | Sequence[str] | None = None
# treatment_bundles is created by catalog's cat_0009 — same shape as
# bil_0009's own depends_on=("pay_0001",) for a cross-module FK.
depends_on: str | Sequence[str] | None = ("cat_0009",)


def upgrade() -> None:
    op.add_column("budget_items", sa.Column("bundle_instance_id", sa.UUID(), nullable=True))
    op.add_column("budget_items", sa.Column("bundle_id", sa.UUID(), nullable=True))
    op.add_column(
        "budget_items",
        sa.Column("bundle_name_snapshot", postgresql.JSONB(), nullable=True),
    )
    op.create_foreign_key(
        "fk_budget_items_bundle_id",
        "budget_items",
        "treatment_bundles",
        ["bundle_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("idx_budget_items_bundle_instance", "budget_items", ["bundle_instance_id"])


def downgrade() -> None:
    op.drop_index("idx_budget_items_bundle_instance", table_name="budget_items")
    op.drop_constraint("fk_budget_items_bundle_id", "budget_items", type_="foreignkey")
    op.drop_column("budget_items", "bundle_name_snapshot")
    op.drop_column("budget_items", "bundle_id")
    op.drop_column("budget_items", "bundle_instance_id")
