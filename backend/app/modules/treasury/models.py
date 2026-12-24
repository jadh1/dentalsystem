"""treasury — cash/bank accounts, transfers, and manual corrections.

Where the money sits (expenses tracks where it went). Balances are
transfer-derived: opening balance plus the signed entry ledger. payment
and expense auto-posting is explicitly Later — wiring money code across
modules needs its own grill (see CLAUDE.md).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base, TimestampMixin


class TreasuryAccount(Base, TimestampMixin):
    """One cash drawer or bank account of a clinic."""

    __tablename__ = "treasury_accounts"

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)

    name: Mapped[str] = mapped_column(String(60))
    # cash | bank | card_clearing (card_clearing added tre_0007, F6: a
    # pending-settlement account for card processor payouts).
    kind: Mapped[str] = mapped_column(String(13), default="cash")
    # Numeric(13, 3), not (12, 2) — tre_0006, F6: lines up with the rest of
    # the financial-architecture program's precision widening (payments,
    # treasury entries) so an account funded in a 3-decimal currency
    # (KWD/BHD/OMR) never silently rounds its own opening balance.
    opening_balance: Mapped[Decimal] = mapped_column(Numeric(13, 3), default=Decimal("0"))
    is_active: Mapped[bool] = mapped_column(default=True)
    # tre_0007, F6: ISO 4217 code. Nullable — existing accounts predate
    # this column and backfilling a real value is a separate
    # reconciliation task, not this migration's job.
    currency: Mapped[str | None] = mapped_column(String(3), default=None)
    # tre_0007, F6: marks the routing default account for a given
    # clinic/kind/currency combination (e.g. "the" default cash account
    # for USD). Guarded by ck_treasury_accounts_default_requires_currency
    # below — an account can only become a default once its currency is
    # resolved.
    is_default: Mapped[bool] = mapped_column(default=False, server_default="false")

    __table_args__ = (
        UniqueConstraint("clinic_id", "name", name="uq_treasury_accounts_clinic_name"),
        CheckConstraint(
            "kind IN ('cash', 'bank', 'card_clearing')",
            name="ck_treasury_accounts_kind",
        ),
        CheckConstraint(
            "NOT is_default OR currency IS NOT NULL",
            name="ck_treasury_accounts_default_requires_currency",
        ),
        # Partial, NULL-safe: at most one default account per
        # (clinic_id, kind, currency). NULLS NOT DISTINCT is required
        # here specifically because plain Postgres partial unique indexes
        # treat every NULL currency as distinct from every other NULL —
        # without it, two is_default=true rows with currency=NULL would
        # silently coexist. (In practice
        # ck_treasury_accounts_default_requires_currency above already
        # forbids is_default=true with currency=NULL, but the index is
        # kept NULLS NOT DISTINCT anyway so it stays correct on its own
        # terms, independent of that other constraint.)
        Index(
            "uq_treasury_accounts_clinic_kind_currency_default",
            "clinic_id",
            "kind",
            "currency",
            unique=True,
            postgresql_where=text("is_default"),
            postgresql_nulls_not_distinct=True,
        ),
    )


class TreasuryEntry(Base, TimestampMixin):
    """One signed movement on an account. Append-only (no update route).

    ``kind``: transfer_out | transfer_in | correction_in | correction_out |
    opening | payment_in (added ``tre_0010``, F6 Task 12 — a
    payment-recorded posting; see that migration's own docstring for why
    it couldn't reuse ``correction_in``/``opening``) | payment_out (added
    ``tre_0011``, F6 Task 13 — its symmetric outflow, a refund funding
    leg) | settlement_out | settlement_in (added ``tre_0012``, F6 Task 15
    — ``SettlementService.confirm_settlement``'s three legs:
    ``settlement_out`` for both clearing-side outflows (``clearing_net``/
    ``clearing_fee`` — the purpose distinction lives in each leg's own
    derived idempotency-key suffix, not in ``kind``), ``settlement_in``
    for the bank-side inflow) | reversal_out | reversal_in (added
    ``tre_0013``, F6 Task 18 — ``SettlementService.reverse_settlement``'s
    two legs: ``reversal_out`` undoes the original ``bank_net`` deposit
    (a confirmed outflow from the settlement's own ``bank_account_id``),
    ``reversal_in`` is the one and only place the reopened money is
    represented — a new *pending* inflow into the settlement's own
    ``card_clearing_account_id``, never a sign-flipped mirror of
    anything already posted). Transfer legs share a ``group_id`` so the
    pair is auditable as one operation; so do every leg of one refund's
    funding cascade, every leg of one settlement, and every leg of one
    reversal. Amounts are always positive; the sign lives in ``kind``.
    """

    __tablename__ = "treasury_entries"

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)
    # RESTRICT, not CASCADE (GitHub #194, migration tre_0004): a CASCADE
    # delete of the account would silently wipe out any entry posted
    # against it in the same race window as delete_account's own
    # count-then-delete check — RESTRICT makes Postgres itself refuse
    # the DELETE if an entry still exists at that moment, closing the
    # TOCTOU window regardless of application-level timing.
    account_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("treasury_accounts.id", ondelete="RESTRICT"),
        index=True,
    )
    group_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), index=True)
    kind: Mapped[str] = mapped_column(String(16))
    # Numeric(13, 3), not (12, 2) — tre_0006, F6: a 3-decimal currency
    # (KWD/BHD/OMR) posting through treasury would otherwise be silently
    # rounded to 2 decimals on every transfer/correction leg.
    amount: Mapped[Decimal] = mapped_column(Numeric(13, 3))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    memo: Mapped[str | None] = mapped_column(Text, default=None)
    # Acting user who recorded the movement (from auth, never the body).
    # Nullable for rows written before this column existed.
    created_by: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id"), default=None, index=True
    )
    # GitHub #193: retry-safe transfer/correction. A transfer's two legs
    # get derived keys (f"{key}:out"/f"{key}:in"); a correction's single
    # row uses the key directly. Unique per clinic via a partial index
    # (tre_0003); NULL (every movement without a caller-supplied key)
    # never collides.
    idempotency_key: Mapped[str | None] = mapped_column(String(100), default=None)
    # tre_0006, F6: pending | confirmed. Lets a future card-clearing/
    # pending-settlement state machine post an entry that doesn't yet
    # count as settled cash, without changing the append-only shape above.
    # server_default so every pre-tre_0006 insert path (which never
    # mentions this column) keeps behaving exactly as before — already
    # settled, confirmed cash.
    status: Mapped[str] = mapped_column(String(10), server_default="confirmed")
    # tre_0006, F6: polymorphic query metadata only (no FK — this module
    # stays depends=[], so it can never FK into payments/expenses/its own
    # future tables). source_type names which module/table source_id
    # points into (e.g. "payment"); both are nullable because most entries
    # (manual transfers/corrections/opening) have no external source at
    # all.
    source_type: Mapped[str | None] = mapped_column(String(20), default=None)
    source_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), default=None)
    # tre_0006, F6: denormalized, no FK (same cross-module-dependency
    # reasoning as source_type/source_id above — points at
    # payments.Payment.id). Set to the originating payment's own id on the
    # first posting and copied forward onto every descendant entry a later
    # settlement/refund/reversal creates from it, so a refund-funding
    # lookup can find every fund ever connected to a payment with one
    # indexed query instead of a recursive lineage walk.
    origin_payment_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), default=None)
    # tre_0009, F6: a cross-currency transfer's two legs each record the
    # *other* currency's own rate/amount on themselves — the same-currency
    # majority of entries never touch these three. fx_rate is Numeric(18, 6),
    # the exchange-rate precision this program already established
    # (organization_exchange_rate_history.rate, Payment.fx_rate_applied) —
    # not Numeric(13, 3), which is this table's own MONEY-amount precision,
    # not a rate's. counter_amount is Numeric(13, 3) because it IS a money
    # amount: the other currency's amount on this same leg. No DB-level
    # cross-field validation here (e.g. amount * fx_rate == counter_amount)
    # — that belongs to the later task that actually writes cross-currency
    # transfers, not this schema-only migration.
    fx_rate: Mapped[Decimal | None] = mapped_column(Numeric(18, 6), default=None)
    counter_amount: Mapped[Decimal | None] = mapped_column(Numeric(13, 3), default=None)
    counter_currency: Mapped[str | None] = mapped_column(String(3), default=None)

    __table_args__ = (
        CheckConstraint(
            "kind IN ('transfer_out', 'transfer_in', 'correction_in', 'correction_out', "
            "'opening', 'payment_in', 'payment_out', 'settlement_out', 'settlement_in', "
            "'reversal_out', 'reversal_in', 'expense_out', 'expense_in')",
            name="ck_treasury_entries_kind",
        ),
        CheckConstraint("amount > 0", name="ck_treasury_entries_amount_positive"),
        CheckConstraint(
            "status IN ('pending', 'confirmed')",
            name="ck_treasury_entries_status",
        ),
        Index(
            "uq_treasury_entries_clinic_idempotency",
            "clinic_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index(
            "ix_treasury_entries_source",
            "source_type",
            "source_id",
        ),
    )


class CardSettlement(Base, TimestampMixin):
    """One card-processor payout: the gross amount the processor collected,
    the fee it kept, and the net it actually deposited in the bank.

    Added ``tre_0008`` (financial architecture program, F6) — schema only
    at that revision. ``SettlementService.confirm_settlement``
    (``settlement.py``, F6 Task 15) writes the original confirmation;
    ``SettlementService.reverse_settlement`` (F6 Task 18) is the writer
    of everything below (``reversed_amount``, ``fee_reversed_amount``,
    ``reversal_type``, ``reversal_reason``, ``reversed_at``,
    ``reversed_by``, ``reversal_idempotency_key``).

    A settlement moves money out of a ``card_clearing`` account (where a
    card payment sits as pending, unsettled funds) and into a ``bank``
    account. Which pending funds a given settlement actually drew down is
    recorded in ``fund_consumptions`` below, not here — a settlement can
    span many pending entries, and the same entry can be partly consumed
    by different consumers.

    Reversals are **type-distinguished**: a ``correction`` (the settlement
    was recorded wrongly — an operator error) and a ``processor_reversal``
    (the processor genuinely clawed the payout back) have the same shape
    but different financial meaning, and must stay distinguishable in the
    audit trail forever. ``reversed_amount``/``fee_reversed_amount`` are
    tracked separately because a processor can hand back the gross without
    refunding its fee.
    """

    __tablename__ = "card_settlements"

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)

    # RESTRICT on both legs, same reasoning as TreasuryEntry.account_id
    # (tre_0004, GitHub #194): an account with settlement history must not
    # be deletable out from under it in a count-then-delete race window.
    card_clearing_account_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("treasury_accounts.id", ondelete="RESTRICT"),
        index=True,
    )
    bank_account_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("treasury_accounts.id", ondelete="RESTRICT"),
        index=True,
    )

    # ISO 4217. A settlement never crosses currencies — both accounts and
    # every consumed entry share this one.
    currency: Mapped[str] = mapped_column(String(3))
    gross_amount: Mapped[Decimal] = mapped_column(Numeric(13, 3))
    fee_amount: Mapped[Decimal] = mapped_column(Numeric(13, 3))
    net_amount: Mapped[Decimal] = mapped_column(Numeric(13, 3))

    # Retry-safe confirmation: a duplicated confirm request reuses the same
    # key and is rejected by the UNIQUE constraint rather than booking a
    # second payout. Globally unique (not per-clinic like
    # TreasuryEntry.idempotency_key) and NOT NULL — unlike a manual
    # transfer, a settlement is never recorded without one.
    idempotency_key: Mapped[str] = mapped_column(String(100), unique=True)
    settled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    confirmed_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"), index=True)

    # confirmed | reversed | partially_reversed
    status: Mapped[str] = mapped_column(String(20), server_default="confirmed")

    reversed_amount: Mapped[Decimal] = mapped_column(
        Numeric(13, 3), default=Decimal("0"), server_default="0"
    )
    fee_reversed_amount: Mapped[Decimal] = mapped_column(
        Numeric(13, 3), default=Decimal("0"), server_default="0"
    )
    # correction | processor_reversal — see the class docstring for why the
    # distinction is load-bearing rather than cosmetic.
    reversal_type: Mapped[str | None] = mapped_column(String(20), default=None)
    reversal_reason: Mapped[str | None] = mapped_column(Text, default=None)
    reversed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    reversed_by: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id"), default=None, index=True
    )
    # Makes a repeated *reversal* request idempotent, independently of the
    # original confirmation's own key. Nullable (most settlements are never
    # reversed); UNIQUE, with Postgres's standard NULLS-DISTINCT semantics
    # so the un-reversed majority never collide with each other.
    reversal_idempotency_key: Mapped[str | None] = mapped_column(
        String(100), unique=True, default=None
    )

    __table_args__ = (
        # The settlement's own conservation rule. Enforced in the database
        # because every later task's arithmetic (fee posting, reversal
        # settlement, reconciliation) assumes it holds unconditionally.
        CheckConstraint(
            "gross_amount = fee_amount + net_amount",
            name="ck_card_settlements_totals",
        ),
        # A processor can only hand back a fee it actually charged.
        CheckConstraint(
            "fee_reversed_amount <= fee_amount",
            name="ck_card_settlements_fee_reversed_within_fee",
        ),
        CheckConstraint(
            "status IN ('confirmed', 'reversed', 'partially_reversed')",
            name="ck_card_settlements_status",
        ),
        CheckConstraint(
            "reversal_type IS NULL OR reversal_type IN ('correction', 'processor_reversal')",
            name="ck_card_settlements_reversal_type",
        ),
    )


class FundConsumption(Base, TimestampMixin):
    """The general fund ledger: "this consumer drew this much from that
    treasury entry."

    Added ``tre_0008`` (financial architecture program, F6). Deliberately
    **general-purpose**, not settlement-specific: every later
    settlement/refund/reversal task records what it drew down here, so
    "how much of this fund is still available?" is one indexed SUM against
    one table rather than a per-feature bespoke calculation.

    ``consumer_id`` is polymorphic and carries **no FK on purpose** — it may
    point at a ``card_settlements`` row, at a refund (which lives in
    ``payments``, a module ``treasury`` does not and must not depend on),
    or at another ``treasury_entries`` row. ``consumer_type`` names which.

    ``amount`` is **signed**: a positive row consumes availability, a
    negative row restores it (a reversal giving back what a settlement
    took). Availability is therefore always
    ``source_entry.amount - SUM(fund_consumptions.amount)``, never a
    stored, drift-prone running total.

    Three invariants are enforced by ``fn_check_fund_consumption_bounds()``
    (a BEFORE INSERT trigger created in ``tre_0008``, *not* by
    ``create_all()`` — see that migration's docstring and
    ``tests/modules/treasury/test_migrations.py``):

    1. **Clinic isolation** — ``clinic_id`` must equal the source entry's
       own ``clinic_id``.
    2. **Valid direction** — the source entry must be either
       ``status='pending'`` (money not yet settled) or
       ``source_type='settlement'`` (a settlement's own bank-inflow leg,
       which is real settled money — ``status='confirmed'`` forever — but
       is still a fund a later refund may draw against). Anything else (a
       plain transfer, a correction, an opening balance, a fee outflow) is
       not a fund and cannot be drawn from.
    3. **Non-negative remaining availability** — the signed sum of every
       consumption for a source entry, including the row being inserted,
       must stay within ``[0, source_entry.amount]``: the lower bound stops
       over-consumption, the upper bound stops a wrongly-large negative row
       from restoring more than was ever consumed.
    """

    __tablename__ = "fund_consumptions"

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)
    source_entry_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("treasury_entries.id", ondelete="RESTRICT"),
    )
    # settlement | refund | settlement_reversal
    consumer_type: Mapped[str] = mapped_column(String(20))
    consumer_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True))
    # Signed — see the class docstring.
    amount: Mapped[Decimal] = mapped_column(Numeric(13, 3))
    consumed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(
            "consumer_type IN ('settlement', 'refund', 'settlement_reversal')",
            name="ck_fund_consumptions_consumer_type",
        ),
        # The duplicate-delivery guard: a redelivered event re-attempting
        # the same consumption for the same consumer collides here instead
        # of double-consuming the source. Its leading column also serves
        # every ``WHERE source_entry_id = ?`` availability lookup (and the
        # trigger's own SUM), so no separate index on that column is needed.
        UniqueConstraint(
            "source_entry_id",
            "consumer_type",
            "consumer_id",
            name="uq_fund_consumptions_source_consumer",
        ),
        Index("ix_fund_consumptions_consumer", "consumer_type", "consumer_id"),
    )


class TreasuryModuleActivation(Base):
    """A real, queryable activation-cutoff log (F6 Task 28) — one row
    per clinic per period this module was actually installed.

    Written by ``TreasuryModule.install``/``.uninstall`` (``__init__.py``):
    every install opens a new row per existing clinic; every uninstall
    closes every currently-open row (``deactivated_at``). No
    ``TimestampMixin`` — ``activated_at``/``deactivated_at`` already are
    this row's own meaningful timestamps; a separate ``created_at`` would
    be redundant with ``activated_at``.

    ``ReconciliationService.plan_activation`` uses this to scope "unposted
    payment/expense/refund" detection to a real **gap** — before the
    clinic's first activation, or between a deactivation and the next
    reactivation. A gap found *after* the clinic's current (open) period
    is a live defect to investigate (treasury was installed and should
    have posted it), never silently treated as reconciliation-eligible.
    """

    __tablename__ = "treasury_module_activations"

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)
    activated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    deactivated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)

    __table_args__ = (
        # At most one OPEN activation period per clinic — the invariant
        # install/uninstall's own bookkeeping depends on.
        Index(
            "uq_treasury_module_activations_one_open_per_clinic",
            "clinic_id",
            unique=True,
            postgresql_where=text("deactivated_at IS NULL"),
        ),
    )


class ReconciliationResolution(Base, TimestampMixin):
    """A human's recorded decision about one gap-scoped reconciliation
    item (F6 Task 28/29) — ``ReconciliationService.resolve``'s own
    table, not a prose description.

    ``marked_already_settled`` has **zero** financial effect by
    construction: no ``TreasuryEntry`` is ever created from this table
    alone — it only proves a human reviewed the gap and confirmed no
    retroactive posting is needed, closing the "documentation alone is
    insufficient" objection this plan's own review raised. The other two
    resolution types (``confirmed_currency``, ``flagged_unresolvable``)
    are equally inert financially — every one of these three is a record
    of a *decision*, never itself a posting.

    ``idempotency_key`` is globally UNIQUE (not per-clinic-partial, same
    reasoning as ``ExpenseCorrection``'s own) since a resolution always
    targets one already-clinic-scoped item.
    """

    __tablename__ = "treasury_reconciliation_resolutions"

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)
    # account_currency | unposted_payment | unposted_expense | unposted_refund
    item_type: Mapped[str] = mapped_column(String(20))
    item_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True))
    # confirmed_currency | marked_already_settled | flagged_unresolvable
    resolution_type: Mapped[str] = mapped_column(String(30))
    resolved_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"), default=None)
    resolved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str] = mapped_column(Text)
    idempotency_key: Mapped[str] = mapped_column(String(100), unique=True)

    __table_args__ = (
        CheckConstraint(
            "item_type IN ('account_currency', 'unposted_payment', 'unposted_expense', "
            "'unposted_refund')",
            name="ck_treasury_reconciliation_resolutions_item_type",
        ),
        CheckConstraint(
            "resolution_type IN ('confirmed_currency', 'marked_already_settled', "
            "'flagged_unresolvable')",
            name="ck_treasury_reconciliation_resolutions_resolution_type",
        ),
        CheckConstraint("reason != ''", name="ck_treasury_reconciliation_resolutions_reason"),
        Index(
            "idx_treasury_reconciliation_resolutions_item",
            "clinic_id",
            "item_type",
            "item_id",
        ),
    )
