"""treasury: ``TreasuryAccount.currency``/``is_default``, widened ``kind``
(``card_clearing``), NULL-safe default-account uniqueness (financial
architecture program, F6).

Adds to ``treasury_accounts``:
- ``currency`` — ISO 4217 code, nullable (existing rows predate this
  column; backfilling a real value is a separate reconciliation task,
  not this migration's job).
- ``is_default`` — marks the routing default account for a given
  ``(clinic_id, kind, currency)`` combination (e.g. "the" default cash
  account for USD). ``server_default='false'`` so every existing row
  and every pre-tre_0007 insert path keeps reading back as not-default.
- ``kind`` widens from ``String(8)`` to ``String(13)`` and gains its
  first-ever CHECK constraint (``ck_treasury_accounts_kind`` — there was
  no explicit CHECK on this column before tre_0007, confirmed by
  reading the model directly), now allowing a third value,
  ``card_clearing``, alongside the existing ``cash``/``bank``.
- ``ck_treasury_accounts_default_requires_currency`` — ``NOT is_default
  OR currency IS NOT NULL``. An account can only be flagged default once
  its currency is resolved, so an unreconciled account can never become
  a routing default.
- ``uq_treasury_accounts_clinic_kind_currency_default`` — partial unique
  index on ``(clinic_id, kind, currency) WHERE is_default``, with
  ``postgresql_nulls_not_distinct=True``. Plain Postgres partial unique
  indexes never consider two NULLs equal, so without this flag two
  ``is_default=true`` rows sharing ``currency=NULL`` would silently
  coexist; ``NULLS NOT DISTINCT`` closes that gap (precedent:
  ``billing``'s ``bil_0006``, ``ix_invoices_series_year_sequential_
  unique``). In practice the CHECK constraint above already forbids
  ``is_default=true`` with a NULL currency, but the index is kept
  NULLS-NOT-DISTINCT anyway so it is correct on its own terms too.

``downgrade()`` drops the new index/constraints/columns and narrows
``kind`` back to ``String(8)`` — safe only if no row has ever used
``card_clearing`` by then; Postgres itself would refuse the narrowing
``alter_column`` otherwise since the value no longer fits.

Revision ID: tre_0007
Revises: tre_0006
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "tre_0007"
down_revision: str | None = "tre_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("treasury_accounts", sa.Column("currency", sa.String(length=3), nullable=True))
    op.add_column(
        "treasury_accounts",
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default="false"),
    )

    op.alter_column(
        "treasury_accounts",
        "kind",
        type_=sa.String(length=13),
        existing_type=sa.String(length=8),
        existing_nullable=False,
    )
    op.create_check_constraint(
        "ck_treasury_accounts_kind",
        "treasury_accounts",
        "kind IN ('cash', 'bank', 'card_clearing')",
    )
    op.create_check_constraint(
        "ck_treasury_accounts_default_requires_currency",
        "treasury_accounts",
        "NOT is_default OR currency IS NOT NULL",
    )

    op.create_index(
        "uq_treasury_accounts_clinic_kind_currency_default",
        "treasury_accounts",
        ["clinic_id", "kind", "currency"],
        unique=True,
        postgresql_where="is_default",
        postgresql_nulls_not_distinct=True,
    )


def downgrade() -> None:
    op.drop_index(
        "uq_treasury_accounts_clinic_kind_currency_default", table_name="treasury_accounts"
    )

    op.drop_constraint(
        "ck_treasury_accounts_default_requires_currency",
        "treasury_accounts",
        type_="check",
    )
    op.drop_constraint("ck_treasury_accounts_kind", "treasury_accounts", type_="check")
    op.alter_column(
        "treasury_accounts",
        "kind",
        type_=sa.String(length=8),
        existing_type=sa.String(length=13),
        existing_nullable=False,
    )

    op.drop_column("treasury_accounts", "is_default")
    op.drop_column("treasury_accounts", "currency")
