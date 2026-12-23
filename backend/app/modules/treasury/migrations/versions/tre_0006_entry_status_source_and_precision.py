"""treasury: entry status/source metadata, origin_payment_id, precision
widening (financial architecture program, F6).

Adds to ``treasury_entries``:
- ``status`` (``pending``|``confirmed``, server_default ``confirmed`` so
  every pre-existing row and every pre-tre_0006 insert path — none of
  which ever mention this column — keep reading back as already-settled
  cash). Lets a future card-clearing/pending-settlement state machine
  post an entry that doesn't yet count as confirmed, without changing
  the append-only shape of this table.
- ``source_type``/``source_id`` — polymorphic query metadata, no FK
  (this module stays ``depends=[]``; the source may be ``payments``,
  ``expenses``, or a future table of this module's own). Indexed
  together for query-time lookups; not unique.
- ``origin_payment_id`` — denormalized, no FK (points at
  ``payments.Payment.id`` for the same cross-module-dependency reason).
  Set to the originating payment's own id on the first posting and
  copied forward onto every descendant entry a later settlement/
  refund/reversal creates from it, so a refund-funding lookup can find
  every fund ever connected to a payment with one indexed query
  instead of a recursive lineage walk.

Also widens ``treasury_entries.amount`` and ``treasury_accounts
.opening_balance`` from ``Numeric(12, 2)`` to ``Numeric(13, 3)`` — a
3-decimal currency (KWD/BHD/OMR) posting or funding through treasury
would otherwise be silently rounded to 2 decimals.

``downgrade()`` narrows both columns straight back to ``Numeric(12, 2)``
via ``alter_column`` — destructive if any row has a genuine 3rd decimal
digit by then (that digit is truncated, not rejected). Fine for a clean
rollback right after this revision lands; do not downgrade past this
point once real 3-decimal data exists without a manual data check first.

Revision ID: tre_0006
Revises: tre_0005
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "tre_0006"
down_revision: str | None = "tre_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "treasury_entries",
        sa.Column("status", sa.String(length=10), nullable=False, server_default="confirmed"),
    )
    op.create_check_constraint(
        "ck_treasury_entries_status",
        "treasury_entries",
        "status IN ('pending', 'confirmed')",
    )

    op.add_column("treasury_entries", sa.Column("source_type", sa.String(length=20), nullable=True))
    op.add_column("treasury_entries", sa.Column("source_id", sa.UUID(), nullable=True))
    op.create_index(
        "ix_treasury_entries_source",
        "treasury_entries",
        ["source_type", "source_id"],
    )

    op.add_column("treasury_entries", sa.Column("origin_payment_id", sa.UUID(), nullable=True))

    op.alter_column(
        "treasury_entries",
        "amount",
        type_=sa.Numeric(13, 3),
        existing_type=sa.Numeric(12, 2),
        existing_nullable=False,
    )
    op.alter_column(
        "treasury_accounts",
        "opening_balance",
        type_=sa.Numeric(13, 3),
        existing_type=sa.Numeric(12, 2),
        existing_nullable=False,
        existing_server_default="0",
    )


def downgrade() -> None:
    op.alter_column(
        "treasury_accounts",
        "opening_balance",
        type_=sa.Numeric(12, 2),
        existing_type=sa.Numeric(13, 3),
        existing_nullable=False,
        existing_server_default="0",
    )
    op.alter_column(
        "treasury_entries",
        "amount",
        type_=sa.Numeric(12, 2),
        existing_type=sa.Numeric(13, 3),
        existing_nullable=False,
    )

    op.drop_column("treasury_entries", "origin_payment_id")

    op.drop_index("ix_treasury_entries_source", table_name="treasury_entries")
    op.drop_column("treasury_entries", "source_id")
    op.drop_column("treasury_entries", "source_type")

    op.drop_constraint("ck_treasury_entries_status", "treasury_entries", type_="check")
    op.drop_column("treasury_entries", "status")
