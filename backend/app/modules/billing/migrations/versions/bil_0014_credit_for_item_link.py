"""billing: invoice_items gains credit_for_item_id (GitHub #180).

Additive, nullable self-referencing FK on `invoice_items` — links a
credit-note line to the specific original invoice-item it reverses.
`NULL` for every non-credit-note line, and for a pre-#180 credit note
whose line predates this column. Lets `InvoiceWorkflowService
.create_credit_note` aggregate how much of *that exact original line*
has already been credited across other credit notes (and other
selections in the same one being created), instead of only the
invoice-wide monetary cap, which let two credit notes each
independently fit the aggregate while jointly crediting more units of
one line than it ever had.

Revision ID: bil_0014
Revises: bil_0013
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "bil_0014"
down_revision: str | None = "bil_0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("invoice_items", sa.Column("credit_for_item_id", sa.UUID(), nullable=True))
    op.create_foreign_key(
        "fk_invoice_items_credit_for_item_id",
        "invoice_items",
        "invoice_items",
        ["credit_for_item_id"],
        ["id"],
    )
    op.create_index(
        "idx_invoice_items_credit_for_item", "invoice_items", ["credit_for_item_id"]
    )


def downgrade() -> None:
    op.drop_index("idx_invoice_items_credit_for_item", table_name="invoice_items")
    op.drop_constraint(
        "fk_invoice_items_credit_for_item_id", "invoice_items", type_="foreignkey"
    )
    op.drop_column("invoice_items", "credit_for_item_id")
