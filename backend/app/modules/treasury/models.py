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

    ``kind``: transfer_out | transfer_in | correction | opening.
    Transfer legs share a ``group_id`` so the pair is auditable as one
    operation. Amounts are always positive; the sign lives in ``kind``.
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

    __table_args__ = (
        CheckConstraint(
            "kind IN ('transfer_out', 'transfer_in', 'correction_in', 'correction_out', 'opening')",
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
