"""billing: invoices gains currency (financial architecture program
F4, CUR-08 foundation).

Additive, nullable `VARCHAR(3)` — mirrors the existing
`billing_name`/`billing_tax_id` null-for-drafts-snapshotted-at-issue
pattern exactly. An issued invoice's legal total must be expressed in
the currency it was actually issued in, immutably: a clinic's
currency override can change after an invoice is issued (financial
architecture program's CUR-01), and nothing previously recorded what
currency a given invoice was actually denominated in at issue time —
re-rendering its PDF/response always re-resolved `effective_currency
(clinic)` live, so a later override change would silently relabel an
old invoice's total in a currency it was never issued in.

A credit note snapshots its `currency` from the original invoice at
creation time (same as `billing_name`/`billing_tax_id` above it) —
not deferred to its own issue time — so it always preserves the
denomination of the document it corrects, even if the clinic's
currency changes between the original invoice and the credit note's
own issuance.

Revision ID: bil_0010
Revises: bil_0009
Create Date: 2026-12-17
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "bil_0010"
down_revision: str | None = "bil_0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "invoices",
        sa.Column("currency", sa.String(length=3), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("invoices", "currency")
