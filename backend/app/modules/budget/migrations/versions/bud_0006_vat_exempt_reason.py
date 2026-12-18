"""budget: budget_items gains vat_exempt_reason (FIN-10, financial
architecture program F5).

Snapshots the chosen VatType's own `legal_note` at the same moment as
the existing `vat_rate` snapshot, so a from-budget invoice line can
inherit a structural exemption reason instead of needing it typed in
by hand every time.

Revision ID: bud_0006
Revises: bud_0005
Create Date: 2026-12-18
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "bud_0006"
down_revision: str | None = "bud_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("budget_items", sa.Column("vat_exempt_reason", sa.String(300), nullable=True))


def downgrade() -> None:
    op.drop_column("budget_items", "vat_exempt_reason")
