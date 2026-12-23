"""treasury: ``card_settlements`` + the general ``fund_consumptions``
ledger and its bounds-enforcing trigger (financial architecture program,
F6).

Two tables and one trigger — the structural foundation every later
settlement/refund/reversal task in this program builds on.

``card_settlements`` — one card-processor payout: the gross the
processor collected, the fee it kept, the net it deposited.
``CHECK gross_amount = fee_amount + net_amount`` is the settlement's own
conservation rule, enforced in the database because every later task's
arithmetic assumes it holds unconditionally. Reversals are
**type-distinguished** (``correction`` — recorded wrongly, an operator
error — vs ``processor_reversal`` — the processor genuinely clawed the
payout back): same shape, different financial meaning, and they must
stay distinguishable in the audit trail forever.
``reversed_amount``/``fee_reversed_amount`` are tracked separately
because a processor can hand back the gross without refunding its fee
(hence the second CHECK, ``fee_reversed_amount <= fee_amount`` — it can
only ever hand back a fee it actually charged).
``reversal_idempotency_key`` is what makes a repeated *reversal* request
idempotent, independently of the original confirmation's own
``idempotency_key``.

``fund_consumptions`` — the general fund ledger: "this consumer drew
this much from that treasury entry." Deliberately general-purpose, not
settlement-specific, so "how much of this fund is still available?" is
one indexed SUM rather than a per-feature bespoke calculation.
``consumer_id`` is polymorphic and carries **no FK on purpose** — it may
point at a ``card_settlements`` row, at a refund (which lives in
``payments``, a module ``treasury`` does not and must not depend on), or
at another ``treasury_entries`` row; ``consumer_type`` names which.
``amount`` is **signed**: positive consumes availability, negative
restores it, so availability is always
``source_entry.amount - SUM(fund_consumptions.amount)`` and never a
stored, drift-prone running total.
``UNIQUE(source_entry_id, consumer_type, consumer_id)`` is the
duplicate-delivery guard — a redelivered event re-attempting the same
consumption collides there instead of double-consuming the source.

``fn_check_fund_consumption_bounds()`` (BEFORE INSERT, FOR EACH ROW)
enforces the three invariants that cannot be expressed as a CHECK
constraint, because all three need the *source row* and/or the rest of
the ledger:

1. **Clinic isolation** — ``NEW.clinic_id`` must equal the source
   entry's own ``clinic_id``. Tenant isolation at the database itself,
   not only in whatever service happens to insert the row.
2. **Valid direction** — the source entry must be either
   ``status = 'pending'`` (money posted but not yet settled) **or**
   ``source_type = 'settlement'``. The OR's second half exists for
   exactly one case: a settlement's own bank-inflow leg is real,
   settled money — it is ``status = 'confirmed'`` from the moment it is
   created and never ``'pending'`` — yet it is still a fund a later
   refund may legitimately draw against. Everything else (a plain
   transfer leg, a correction, an opening balance, a fee outflow) fails
   both halves and is correctly rejected: those are not funds anything
   draws down. The comparison is written NULL-safely
   (``source_type IS DISTINCT FROM 'settlement'``) because
   ``source_type`` is nullable and three-valued logic would otherwise
   turn ``NOT (false OR NULL)`` into ``NULL``, which ``IF`` treats as
   "don't raise" — silently admitting every ``source_type IS NULL``
   entry.
3. **Non-negative remaining availability** — ``remaining =
   source_entry.amount - (signed sum of existing consumptions +
   NEW.amount)`` must stay within ``[0, source_entry.amount]``. The
   lower bound stops over-consumption; the **upper** bound stops a
   wrongly-large *negative* row from restoring more than was ever
   consumed (money conjured from nothing).

The function takes ``FOR NO KEY UPDATE`` on the source entry before
reading the ledger, so two concurrent consumptions against the same
source serialize instead of both passing a stale availability check and
jointly over-consuming. ``FOR NO KEY UPDATE`` rather than ``FOR
UPDATE``: it is the weakest lock that still conflicts with itself (which
is all this needs) and does not conflict with the ``FOR KEY SHARE`` lock
the ``source_entry_id`` foreign key itself takes on the parent row.
**Proven, not merely reasoned about**:
``tests/modules/treasury/test_fund_consumption_concurrency.py`` drives two
genuinely independent connections against one source entry. With the
lock, exactly one of two jointly-impossible consumptions commits and the
loser blocks on the row lock before being refused; with the clause
removed (verified by actually removing it from the live function and
re-running), **both commit** — 120.000 consumed against a 100.000 source
entry, the loser resolving in ~11ms having never waited. Do not drop the
clause on the assumption that the ``remaining`` arithmetic alone is
sufficient; it is not.

``CREATE OR REPLACE FUNCTION``, never a bare ``CREATE`` — this suite's
test harness resets schemas by dropping tables and re-stamping
``alembic_version`` directly, which never cleans up a FUNCTION object, so
a bare ``CREATE`` hits ``DuplicateFunctionError`` on any re-run (precedent
and full reasoning: core migration ``0025``).

Nothing writes either table at this revision — the services that do
(``confirm_settlement``/``reverse_settlement`` and the refund-funding
path) land in later tasks of this same program. This revision is schema
only.

Revision ID: tre_0008
Revises: tre_0007
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "tre_0008"
down_revision: str | None = "tre_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# Exported as module-level constants (not inlined into ``upgrade()``) so
# the regression tests can install this exact DDL — one source of truth —
# onto a ``Base.metadata.create_all()``-built test database, which by
# construction knows nothing about a raw-SQL function/trigger defined in a
# migration. See tests/modules/treasury/test_migrations.py.
FUND_CONSUMPTION_BOUNDS_FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION fn_check_fund_consumption_bounds() RETURNS trigger AS $$
DECLARE
    v_source_clinic_id uuid;
    v_source_amount numeric(13, 3);
    v_source_status text;
    v_source_type text;
    v_consumed numeric(13, 3);
    v_remaining numeric(13, 3);
BEGIN
    -- FOR NO KEY UPDATE: serializes concurrent consumptions against the
    -- same source entry (otherwise two could both read a stale
    -- availability and jointly over-consume), without conflicting with
    -- the FOR KEY SHARE lock the source_entry_id foreign key itself takes
    -- on this same parent row. Do NOT remove this clause: with it removed
    -- from the live function, two concurrent 60.000 consumptions against
    -- a 100.000 entry BOTH commit (measured). The test that proves it is
    -- tests/modules/treasury/test_fund_consumption_concurrency.py.
    SELECT clinic_id, amount, status, source_type
      INTO v_source_clinic_id, v_source_amount, v_source_status, v_source_type
      FROM treasury_entries
     WHERE id = NEW.source_entry_id
       FOR NO KEY UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION
            'fund_consumptions: source treasury entry % does not exist',
            NEW.source_entry_id;
    END IF;

    IF NEW.clinic_id IS DISTINCT FROM v_source_clinic_id THEN
        RAISE EXCEPTION
            'fund_consumptions: clinic_id % does not match source treasury entry % (clinic_id %)',
            NEW.clinic_id, NEW.source_entry_id, v_source_clinic_id;
    END IF;

    -- IS DISTINCT FROM, not <>: source_type is nullable, and plain
    -- three-valued logic would turn NOT (false OR NULL) into NULL, which
    -- IF treats as "don't raise" -- silently admitting every
    -- source_type IS NULL entry.
    IF v_source_status <> 'pending' AND v_source_type IS DISTINCT FROM 'settlement' THEN
        RAISE EXCEPTION
            'fund_consumptions: source treasury entry % is not consumable '
            '(status=%, source_type=%)',
            NEW.source_entry_id, v_source_status, v_source_type;
    END IF;

    SELECT COALESCE(SUM(amount), 0) INTO v_consumed
      FROM fund_consumptions
     WHERE source_entry_id = NEW.source_entry_id;

    v_remaining := v_source_amount - (v_consumed + NEW.amount);

    IF v_remaining < 0 THEN
        RAISE EXCEPTION
            'fund_consumptions: over-consumption of source treasury entry % '
            '(amount %, already consumed %, requested %)',
            NEW.source_entry_id, v_source_amount, v_consumed, NEW.amount;
    END IF;

    IF v_remaining > v_source_amount THEN
        RAISE EXCEPTION
            'fund_consumptions: over-restoration of source treasury entry % '
            '(amount %, already consumed %, requested %)',
            NEW.source_entry_id, v_source_amount, v_consumed, NEW.amount;
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql
"""

FUND_CONSUMPTION_BOUNDS_TRIGGER_SQL = """
CREATE TRIGGER trg_check_fund_consumption_bounds
BEFORE INSERT ON fund_consumptions
FOR EACH ROW EXECUTE FUNCTION fn_check_fund_consumption_bounds()
"""


def upgrade() -> None:
    op.create_table(
        "card_settlements",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("clinic_id", sa.UUID(), nullable=False),
        sa.Column("card_clearing_account_id", sa.UUID(), nullable=False),
        sa.Column("bank_account_id", sa.UUID(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("gross_amount", sa.Numeric(13, 3), nullable=False),
        sa.Column("fee_amount", sa.Numeric(13, 3), nullable=False),
        sa.Column("net_amount", sa.Numeric(13, 3), nullable=False),
        sa.Column("idempotency_key", sa.String(length=100), nullable=False),
        sa.Column("settled_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confirmed_by", sa.UUID(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="confirmed"),
        sa.Column("reversed_amount", sa.Numeric(13, 3), nullable=False, server_default="0"),
        sa.Column("fee_reversed_amount", sa.Numeric(13, 3), nullable=False, server_default="0"),
        sa.Column("reversal_type", sa.String(length=20), nullable=True),
        sa.Column("reversal_reason", sa.Text(), nullable=True),
        sa.Column("reversed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reversed_by", sa.UUID(), nullable=True),
        sa.Column("reversal_idempotency_key", sa.String(length=100), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["clinic_id"], ["clinics.id"]),
        sa.ForeignKeyConstraint(
            ["card_clearing_account_id"], ["treasury_accounts.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["bank_account_id"], ["treasury_accounts.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["confirmed_by"], ["users.id"]),
        sa.ForeignKeyConstraint(["reversed_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key"),
        sa.UniqueConstraint("reversal_idempotency_key"),
        sa.CheckConstraint(
            "gross_amount = fee_amount + net_amount",
            name="ck_card_settlements_totals",
        ),
        sa.CheckConstraint(
            "fee_reversed_amount <= fee_amount",
            name="ck_card_settlements_fee_reversed_within_fee",
        ),
        sa.CheckConstraint(
            "status IN ('confirmed', 'reversed', 'partially_reversed')",
            name="ck_card_settlements_status",
        ),
        sa.CheckConstraint(
            "reversal_type IS NULL OR reversal_type IN ('correction', 'processor_reversal')",
            name="ck_card_settlements_reversal_type",
        ),
    )
    op.create_index("ix_card_settlements_clinic_id", "card_settlements", ["clinic_id"])
    op.create_index(
        "ix_card_settlements_card_clearing_account_id",
        "card_settlements",
        ["card_clearing_account_id"],
    )
    op.create_index("ix_card_settlements_bank_account_id", "card_settlements", ["bank_account_id"])
    op.create_index("ix_card_settlements_confirmed_by", "card_settlements", ["confirmed_by"])
    op.create_index("ix_card_settlements_reversed_by", "card_settlements", ["reversed_by"])

    op.create_table(
        "fund_consumptions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("clinic_id", sa.UUID(), nullable=False),
        sa.Column("source_entry_id", sa.UUID(), nullable=False),
        sa.Column("consumer_type", sa.String(length=20), nullable=False),
        sa.Column("consumer_id", sa.UUID(), nullable=False),
        sa.Column("amount", sa.Numeric(13, 3), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["clinic_id"], ["clinics.id"]),
        sa.ForeignKeyConstraint(["source_entry_id"], ["treasury_entries.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "source_entry_id",
            "consumer_type",
            "consumer_id",
            name="uq_fund_consumptions_source_consumer",
        ),
        sa.CheckConstraint(
            "consumer_type IN ('settlement', 'refund', 'settlement_reversal')",
            name="ck_fund_consumptions_consumer_type",
        ),
    )
    op.create_index("ix_fund_consumptions_clinic_id", "fund_consumptions", ["clinic_id"])
    op.create_index(
        "ix_fund_consumptions_consumer", "fund_consumptions", ["consumer_type", "consumer_id"]
    )

    op.execute(FUND_CONSUMPTION_BOUNDS_FUNCTION_SQL)
    op.execute(FUND_CONSUMPTION_BOUNDS_TRIGGER_SQL)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_check_fund_consumption_bounds ON fund_consumptions")
    # CASCADE for the same reason core 0025 uses it: a DROP that leaves a
    # dependent object behind fails outright, and nothing can meaningfully
    # survive this function's removal anyway.
    op.execute("DROP FUNCTION IF EXISTS fn_check_fund_consumption_bounds() CASCADE")

    op.drop_index("ix_fund_consumptions_consumer", table_name="fund_consumptions")
    op.drop_index("ix_fund_consumptions_clinic_id", table_name="fund_consumptions")
    op.drop_table("fund_consumptions")

    op.drop_index("ix_card_settlements_reversed_by", table_name="card_settlements")
    op.drop_index("ix_card_settlements_confirmed_by", table_name="card_settlements")
    op.drop_index("ix_card_settlements_bank_account_id", table_name="card_settlements")
    op.drop_index("ix_card_settlements_card_clearing_account_id", table_name="card_settlements")
    op.drop_index("ix_card_settlements_clinic_id", table_name="card_settlements")
    op.drop_table("card_settlements")
