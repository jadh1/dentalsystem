"""billing: bundle provenance tags on invoice_items (GitHub #50, DF-49 · B10).

Additive, nullable columns copied straight through from the source
BudgetItem in InvoiceService.create_from_budget — same shape as
budget's bud_0009_bundle_tags.py and treatment_plan's
tp_0007_bundle_tags.py. Never read by discount/proration/partial-
invoicing logic; a bundle member line is indistinguishable from an
ordinary line to every other code path here.

NOTE: at the time this was written, another concurrent branch had an
uncommitted, not-yet-merged invoice_items migration also numbered
bil_0014 (adding credit_for_item_id). If that lands on main first,
this migration must be renumbered (and its down_revision updated)
before merging — see the ship-phase coordination note in the PR
description.

Revision ID: bil_0014
Revises: bil_0013
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "bil_0014"
down_revision: str | None = "bil_0013"
branch_labels: str | Sequence[str] | None = None
# treatment_bundles is created by catalog's cat_0009 — same shape as
# bil_0009's own depends_on=("pay_0001",) for a cross-module FK.
depends_on: str | Sequence[str] | None = ("cat_0009",)


def upgrade() -> None:
    op.add_column("invoice_items", sa.Column("bundle_instance_id", sa.UUID(), nullable=True))
    op.add_column("invoice_items", sa.Column("bundle_id", sa.UUID(), nullable=True))
    op.add_column(
        "invoice_items",
        sa.Column("bundle_name_snapshot", postgresql.JSONB(), nullable=True),
    )
    op.create_foreign_key(
        "fk_invoice_items_bundle_id",
        "invoice_items",
        "treatment_bundles",
        ["bundle_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("idx_invoice_items_bundle_instance", "invoice_items", ["bundle_instance_id"])


def downgrade() -> None:
    op.drop_index("idx_invoice_items_bundle_instance", table_name="invoice_items")
    op.drop_constraint("fk_invoice_items_bundle_id", "invoice_items", type_="foreignkey")
    op.drop_column("invoice_items", "bundle_name_snapshot")
    op.drop_column("invoice_items", "bundle_id")
    op.drop_column("invoice_items", "bundle_instance_id")
