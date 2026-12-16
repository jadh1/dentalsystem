"""core: Organization becomes the authoritative currency source
(financial architecture program F2, CUR-01).

Adds ``organizations.base_currency`` (required, default USD — not EUR;
this product's default market is Lebanon, see country_presets.py) and
``organizations.secondary_currency`` (optional, nullable forever — most
organizations operate in a single currency). ``clinics.currency``
becomes an optional override (nullable, no more server default) — NULL
means "inherit the organization's setting," not "unset/invalid". Every
runtime consumer goes through the one shared resolver in
``app/core/utils/currency.py`` from this point on (``effective_currency``
/ ``effective_clinic_currency``).

**Effective-currency preservation is the whole point of this migration**
— no existing clinic's resolved currency changes as a side effect,
mirroring migration 0018's identical treatment of timezone:

1. Add ``organizations.base_currency``, nullable at first.
2. Backfill: where every clinic in an organization already shares one
   identical (even if coincidentally defaulted) currency value, promote
   that shared value to the organization and clear those clinics' own
   column to NULL — they now *inherit* the exact same value they used
   to store directly, so the resolved result is byte-identical before
   and after. This also covers the common single-clinic-per-organization
   case (trivially "every clinic agrees" with itself) and the
   zero-clinic case (nothing to promote). Where an organization's
   clinics disagree, the organization gets the product default (USD)
   and every one of its clinics keeps its own value as an explicit
   override, completely unchanged — nothing about what those clinics
   resolve to changes either.
3. Enforce ``organizations.base_currency`` NOT NULL (now safe — every
   row has one) and drop ``clinics.currency``'s NOT NULL + server
   default (an override is optional by definition).

``test_organization_currency_migration.py`` proves this with a live
before/after equality check across zero-clinic, one-clinic, and
multi-clinic (matching and differing) organizations — not asserted by
inspection alone.

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-16
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0021"
down_revision: str | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_DEFAULT_CURRENCY = "USD"


def upgrade() -> None:
    op.add_column("organizations", sa.Column("base_currency", sa.String(length=3), nullable=True))
    op.add_column(
        "organizations", sa.Column("secondary_currency", sa.String(length=3), nullable=True)
    )

    # clinics.currency must become nullable BEFORE the backfill below can
    # set any row to NULL — doing this after would 23502 on the first
    # homogeneous organization.
    op.alter_column("clinics", "currency", nullable=True, server_default=None)

    # Step 1: where every clinic in an organization already agrees on one
    # currency value (including the trivial single-clinic case), promote
    # it to the organization and clear those clinics' own column — they
    # now inherit the identical value they used to store directly.
    op.execute(
        """
        WITH homogeneous AS (
            SELECT organization_id, MIN(currency) AS shared_currency
            FROM clinics
            WHERE organization_id IS NOT NULL
            GROUP BY organization_id
            HAVING COUNT(DISTINCT currency) = 1
        )
        UPDATE organizations o
        SET base_currency = h.shared_currency
        FROM homogeneous h
        WHERE o.id = h.organization_id
        """
    )
    op.execute(
        """
        WITH homogeneous AS (
            SELECT organization_id
            FROM clinics
            WHERE organization_id IS NOT NULL
            GROUP BY organization_id
            HAVING COUNT(DISTINCT currency) = 1
        )
        UPDATE clinics c
        SET currency = NULL
        FROM homogeneous h
        WHERE c.organization_id = h.organization_id
        """
    )

    # Step 2: every remaining organization (zero clinics, or clinics that
    # disagreed) gets the product default. Those clinics' own (differing)
    # values are untouched — they keep resolving to exactly what they
    # resolved to before, now as an explicit override instead of the only
    # value that ever existed.
    op.execute(
        f"UPDATE organizations SET base_currency = '{_DEFAULT_CURRENCY}' "
        "WHERE base_currency IS NULL"
    )

    op.alter_column(
        "organizations",
        "base_currency",
        nullable=False,
        server_default=sa.text(f"'{_DEFAULT_CURRENCY}'"),
    )


def downgrade() -> None:
    # Restore every clinic's own value before the column becomes
    # mandatory again — a clinic currently inheriting (NULL) gets its
    # organization's currency written back directly, so no clinic's
    # effective currency changes on the way down either. Known
    # limitation, stated explicitly: if an organization's currency was
    # changed *after* this migration ran (post-upgrade), a clinic that
    # was inheriting at upgrade time now inherits the *new* value on
    # downgrade, not the value it had at upgrade time — downgrading
    # after using the new settings is a data-losing operation by
    # nature, same as any schema rollback after real writes against the
    # new shape.
    op.execute(
        """
        UPDATE clinics c
        SET currency = o.base_currency
        FROM organizations o
        WHERE c.organization_id = o.id AND c.currency IS NULL
        """
    )
    op.alter_column(
        "clinics",
        "currency",
        nullable=False,
        server_default=_DEFAULT_CURRENCY,
    )

    op.drop_column("organizations", "secondary_currency")
    op.drop_column("organizations", "base_currency")
