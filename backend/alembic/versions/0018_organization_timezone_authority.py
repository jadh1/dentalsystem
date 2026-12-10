"""core: Organization becomes the authoritative timezone/display-format
source (date/time architecture program, product decision — Option 1).

Adds ``organizations.timezone`` (required, default Asia/Beirut),
``organizations.date_format``, ``organizations.time_format``.
``clinics.timezone`` becomes an optional override (nullable, no more
server default) — NULL means "inherit the organization's setting," not
"unset/invalid". Every runtime consumer goes through the one shared
resolver in ``app/core/utils/dates.py`` from this point on
(``effective_timezone`` / ``effective_clinic_timezone``).

**Effective-timezone preservation is the whole point of this migration**
— no existing clinic's resolved timezone changes as a side effect:

1. Add the new ``organizations`` columns, nullable at first.
2. Backfill ``organizations.timezone``: where every clinic in an
   organization already shares one identical (even if coincidentally
   defaulted) timezone value, promote that shared value to the
   organization and clear those clinics' own column to NULL — they now
   *inherit* the exact same value they used to store directly, so the
   resolved result is byte-identical before and after. This also
   covers the common single-clinic-per-organization case (trivially
   "every clinic agrees" with itself) and the zero-clinic case
   (nothing to promote). Where an organization's clinics disagree,
   the organization gets the product default (``Asia/Beirut``) and
   every one of its clinics keeps its own value as an explicit
   override, completely unchanged — nothing about what those clinics
   resolve to changes either.
3. Enforce ``organizations.timezone``/``date_format``/``time_format``
   NOT NULL (now safe — every row has one) and drop
   ``clinics.timezone``'s NOT NULL + server default (an override is
   optional by definition).

``test_organization_timezone_migration.py`` proves this with a live
before/after equality check across zero-clinic, one-clinic, and
multi-clinic (matching and differing) organizations — not asserted by
inspection alone.

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-09
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_DEFAULT_TIMEZONE = "Asia/Beirut"
_DEFAULT_DATE_FORMAT = "DD/MM/YYYY"
_DEFAULT_TIME_FORMAT = "12h"


def upgrade() -> None:
    op.add_column("organizations", sa.Column("timezone", sa.String(length=64), nullable=True))
    op.add_column(
        "organizations", sa.Column("date_format", sa.String(length=10), nullable=True)
    )
    op.add_column("organizations", sa.Column("time_format", sa.String(length=3), nullable=True))

    # clinics.timezone must become nullable BEFORE the backfill below can
    # set any row to NULL — doing this after would 23502 on the first
    # homogeneous organization.
    op.alter_column("clinics", "timezone", nullable=True, server_default=None)

    # Step 1: where every clinic in an organization already agrees on one
    # timezone value (including the trivial single-clinic case), promote
    # it to the organization and clear those clinics' own column — they
    # now inherit the identical value they used to store directly.
    op.execute(
        """
        WITH homogeneous AS (
            SELECT organization_id, MIN(timezone) AS shared_timezone
            FROM clinics
            WHERE organization_id IS NOT NULL
            GROUP BY organization_id
            HAVING COUNT(DISTINCT timezone) = 1
        )
        UPDATE organizations o
        SET timezone = h.shared_timezone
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
            HAVING COUNT(DISTINCT timezone) = 1
        )
        UPDATE clinics c
        SET timezone = NULL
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
        f"UPDATE organizations SET timezone = '{_DEFAULT_TIMEZONE}' WHERE timezone IS NULL"
    )
    op.execute(
        f"UPDATE organizations SET date_format = '{_DEFAULT_DATE_FORMAT}' WHERE date_format IS NULL"
    )
    op.execute(
        f"UPDATE organizations SET time_format = '{_DEFAULT_TIME_FORMAT}' WHERE time_format IS NULL"
    )

    op.alter_column("organizations", "timezone", nullable=False)
    op.alter_column("organizations", "date_format", nullable=False)
    op.alter_column("organizations", "time_format", nullable=False)


def downgrade() -> None:
    # Restore every clinic's own value before the column becomes
    # mandatory again — a clinic currently inheriting (NULL) gets its
    # organization's timezone written back directly, so no clinic's
    # effective timezone changes on the way down either. Known
    # limitation, stated explicitly: if an organization's timezone was
    # changed *after* this migration ran (post-upgrade), a clinic that
    # was inheriting at upgrade time now inherits the *new* value on
    # downgrade, not the value it had at upgrade time — downgrading
    # after using the new settings is a data-losing operation by
    # nature, same as any schema rollback after real writes against the
    # new shape.
    op.execute(
        """
        UPDATE clinics c
        SET timezone = o.timezone
        FROM organizations o
        WHERE c.organization_id = o.id AND c.timezone IS NULL
        """
    )
    op.alter_column(
        "clinics",
        "timezone",
        nullable=False,
        server_default="Europe/Madrid",
    )

    op.drop_column("organizations", "time_format")
    op.drop_column("organizations", "date_format")
    op.drop_column("organizations", "timezone")
