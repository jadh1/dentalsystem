"""core: shared Postgres function for organization-currency-change
locking (financial architecture program F2 correction, 2026-12-17).

**The gap being closed**: ``lock_organization_currency_change``
(``core/utils/currency.py``) acquires ``pg_advisory_xact_lock`` keyed on
the organization id — but it is the *only* caller that ever takes that
lock. An advisory lock only serializes against another transaction that
takes the *same* lock; nothing else in this codebase ever did, so the
base-currency-change endpoint's check-then-change sequence was never
actually protected against a concurrent financial write racing it —
only against a second, concurrent currency-change request for the same
organization. "Every relevant financial writer must participate in the
same serialization mechanism" (the correction this migration
implements) cannot be achieved by remembering to add a lock call at
every current *and future* write call site across five different
modules — that is exactly the kind of thing a forgotten call site
quietly breaks. The chokepoint has to be the database itself.

This migration creates one shared trigger function,
``fn_lock_org_currency_change()``: given a row whose ``clinic_id``
resolves to an organization, it takes a **shared** advisory
transaction lock (``pg_advisory_xact_lock_shared``) on that
organization's currency-change key before the triggering INSERT/UPDATE
is allowed to proceed. Many concurrent financial writers can hold the
shared lock at once (they don't conflict with each other) — only the
currency-change endpoint's **exclusive** lock
(``pg_advisory_xact_lock``, unchanged) actually blocks on it, which is
the correct semantics: an exclusive lock waits for every currently-
in-flight shared holder to finish, and blocks any new shared
acquisition from starting until it releases, so the base-currency
check-then-change sequence can never interleave with a financial write
landing on either side of it.

The function itself lives here (core, no table dependency — safe
regardless of migration ordering relative to any module). Each of the
five modules owning one of the six financial-activity tables
(``patient_earned_entries``/``payments`` — payments; ``invoices`` —
billing; ``budgets`` — budget; ``expenses``; ``treasury_entries`` —
treasury) attaches its own trigger to its own table in its own
migration branch, each declaring ``depends_on = ("0025",)`` so Alembic
orders this function's creation first regardless of which branch's
head happens to run next.

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-17
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0025"
down_revision: str | None = "0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # CREATE OR REPLACE, not a bare CREATE: several test-harness helpers in
    # this suite "reset the schema" by dropping every row from
    # pg_tables (DROP TABLE ... CASCADE) and re-stamping alembic_version
    # directly, rather than running real downgrades — which never
    # touches a FUNCTION (not a table) at all. Re-running this migration
    # afterward would hit DuplicateFunctionError on a bare CREATE
    # (confirmed directly: test_organization_currency_migration.py /
    # test_organization_timezone_migration.py's identical
    # _drop_public_schema pattern reproduced exactly this). This
    # function is also the first non-table schema object any core
    # migration in this codebase has ever added, which is why no
    # existing migration needed this guard before.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION fn_lock_org_currency_change() RETURNS trigger AS $$
        DECLARE
            v_org_id uuid;
        BEGIN
            SELECT organization_id INTO v_org_id FROM clinics WHERE id = NEW.clinic_id;
            IF v_org_id IS NOT NULL THEN
                PERFORM pg_advisory_xact_lock_shared(
                    hashtextextended('organization_currency_change:' || v_org_id::text, 0)
                );
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
        """
    )


def downgrade() -> None:
    # CASCADE: if any module-branch trigger built on this function
    # hasn't been downgraded first (branch downgrade order isn't
    # guaranteed relative to this one), a plain DROP would fail with a
    # dependency error. Dropping those triggers along with the function
    # on a full downgrade is the correct outcome — they can't do
    # anything meaningful without it.
    op.execute("DROP FUNCTION IF EXISTS fn_lock_org_currency_change() CASCADE")
