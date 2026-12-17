"""core: organization_financial_settings gains currency_display_mode
(financial architecture program F2 correction, 2026-12-17).

A persistent, organization-level preference for whether monetary amounts
are shown in the base currency alone ("single") or alongside the
secondary currency's equivalent ("dual") — independent of which
currencies a clinic actually *accepts* at checkout (CUR-04/§11, a
completely separate concern: an organization can display single while
still collecting payment in either currency, or display dual while
only ever actually collecting the base currency).

This migration is the foundation only — the column, its default, and
the settings endpoint. Full application-wide adoption (every money
surface actually reading this preference and rendering accordingly) is
tracked through F7, same sequencing F2's own currency-formatter work
used for CUR-02 in F1.

Purely additive — no existing column or row is touched. Defaults to
``single`` for every organization, new and existing alike: dual display
is an enhancement a clinic opts into once it actually configures a
secondary currency, never a surprise default.

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-17
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0024"
down_revision: str | None = "0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "organization_financial_settings",
        sa.Column(
            "currency_display_mode",
            sa.String(length=10),
            nullable=False,
            server_default="single",
        ),
    )
    op.create_check_constraint(
        "ck_currency_display_mode_valid",
        "organization_financial_settings",
        "currency_display_mode IN ('single', 'dual')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_currency_display_mode_valid",
        "organization_financial_settings",
        type_="check",
    )
    op.drop_column("organization_financial_settings", "currency_display_mode")
