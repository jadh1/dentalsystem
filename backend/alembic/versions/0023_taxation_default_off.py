"""core: taxation_enabled defaults to False for new organizations
(financial architecture program F2 correction, 2026-12-17).

Product correction: taxation must be *optional and disabled by default*
for a brand-new organization — a clinic that never configures tax
should never silently start charging VAT it never set up. The original
F2 design defaulted ``taxation_enabled`` to ``True`` specifically to
preserve existing behavior (every organization was implicitly "always
taxed" before this flag existed at all); that reasoning is still
correct for every organization that *already exists*, just not for one
created from this point on.

**Effective-value preservation, same pattern as 0018/0021**: an
organization with no ``organization_financial_settings`` row resolves
to "taxation enabled" today (lazy-create convention — no row is the
default/unconfigured state, and the column's own server default is
``true``). Flipping that default to ``false`` for *every* organization,
including ones that already existed and have real financial history
priced under the old "always taxed" assumption, would silently zero
out VAT on their very next invoice/budget line — exactly the kind of
silent historical reclassification this program's §7 base-currency
protection already refuses to allow for currency, and must equally
refuse here for tax policy.

So: before the default changes, explicitly materialize a
``taxation_enabled = true`` row for every organization that does not
yet have one — this freezes the pre-change implicit behavior as an
explicit, permanent fact for every organization that existed at
migration time. Only *after* that backfill does the column's default
flip to ``false``, so a lazy-create for a genuinely new organization
(the only kind that can ever hit the new default, since every existing
one now has its own explicit row) gets taxation off by default.

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-17
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0023"
down_revision: str | None = "0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Freeze every existing organization's implicit "always taxed"
    # behavior as an explicit row, before the default changes under it.
    op.execute(
        """
        INSERT INTO organization_financial_settings
            (organization_id, taxation_enabled, created_at, updated_at)
        SELECT o.id, true, now(), now()
        FROM organizations o
        WHERE NOT EXISTS (
            SELECT 1 FROM organization_financial_settings s
            WHERE s.organization_id = o.id
        )
        """
    )

    op.alter_column(
        "organization_financial_settings",
        "taxation_enabled",
        server_default=sa.text("false"),
    )


def downgrade() -> None:
    # Restore the "enabled by default" server default. The backfilled
    # rows above are left in place deliberately — removing them would
    # make every organization that existed at upgrade time fall back to
    # lazy-create/no-row again, which (under the restored true default)
    # resolves to the same effective value anyway, so there is nothing
    # unsafe about leaving them; deleting them would only reintroduce
    # the ambiguity "no row" previously had.
    op.alter_column(
        "organization_financial_settings",
        "taxation_enabled",
        server_default=sa.text("true"),
    )
