"""Payments module database models."""

from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING
from uuid import uuid4

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base, TimestampMixin

if TYPE_CHECKING:
    from app.core.auth.models import Clinic, User
    from app.modules.budget.models import Budget
    from app.modules.patients.models import Patient


# Allowed payment methods (kept as plain list — schemas validate via Literal).
PAYMENT_METHODS = [
    "cash",
    "card",
    "bank_transfer",
    "direct_debit",
    "insurance",
    # India (#365 / #263): gateway modules and the IN-gated chip use these.
    "upi",
    "netbanking",
    "other",
]

# Allocation targets that don't require a foreign key (``on_account``)
# vs targets backed by another row (``budget``).
ALLOCATION_TARGET_TYPES = ["budget", "on_account"]

# Closed list of refund reason codes. UI shows localized labels; this is
# the storage form. ``other`` allows free-text reason_note for the long
# tail.
REFUND_REASON_CODES = [
    "duplicate",
    "overpaid",
    "treatment_cancelled",
    "dispute",
    "other",
    # F6 (financial architecture program, Task 16): a direct-debit payment
    # bounced back by the bank after it was already recorded/allocated.
    "payment_returned",
]


class Payment(Base, TimestampMixin):
    """A patient cash-in event.

    The amount is gross, in ``currency`` — the currency actually
    collected (cash handed over, card charged). Reductions happen via
    ``Refund`` rows. A payment's ``PaymentAllocation`` rows sum to its
    ``base_currency_equivalent`` (invariant enforced in the service
    layer) — not to ``amount`` directly, except in the overwhelmingly
    common case where ``currency`` already *is* the organization's base
    currency, where the two are identical by construction.

    CUR-04 (financial architecture program F4): before this, ``currency``
    was always whatever ``effective_currency(clinic)`` returned at write
    time — a clinic's one configured currency, never a per-payment
    choice. A payment can now be collected in either the organization's
    base or secondary currency regardless of the clinic's own effective
    currency (e.g. a patient paying cash in the secondary currency while
    the clinic bills in the base one). ``fx_rate_applied``/
    ``base_currency_equivalent`` are frozen at record time (invariant
    #17) — a later exchange-rate change never retroactively changes an
    already-recorded payment's own equivalent.
    """

    __tablename__ = "payments"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)
    patient_id: Mapped[UUID] = mapped_column(ForeignKey("patients.id"), index=True)

    # Numeric(13, 3), not (12, 2) (GitHub #10, DF-09 CUR-DB): a 3-decimal
    # currency (KWD/BHD/OMR) couldn't be stored exactly at 2 decimal
    # places — see this module's CHANGELOG for the full writeup.
    amount: Mapped[Decimal] = mapped_column(Numeric(13, 3))
    currency: Mapped[str] = mapped_column(String(3))  # snapshot of Clinic.currency
    # CUR-04 — null when currency already is the organization's base
    # currency (the overwhelmingly common case; also every payment
    # recorded before this feature shipped). Otherwise the rate from
    # `organization_exchange_rate_history` applied at record time —
    # secondary-currency units per one base-currency unit, same
    # convention as that table's own `rate` column.
    fx_rate_applied: Mapped[Decimal | None] = mapped_column(Numeric(18, 6), default=None)
    # CUR-04 — `amount` converted to the organization's base currency.
    # Equal to `amount` exactly when `currency` already is the base
    # currency. This, not `amount`, is what every `PaymentAllocation`
    # for this payment must sum to.
    base_currency_equivalent: Mapped[Decimal] = mapped_column(Numeric(13, 3))
    # §11 (mixed-currency checkout) — a plain grouping key shared by every
    # Payment row created from one Collect Payment action with more than
    # one currency/method portion. Null for an ordinary single-portion
    # payment. No FK target; nothing else references it.
    collection_batch_id: Mapped[UUID | None] = mapped_column(UUID(as_uuid=True), default=None)
    method: Mapped[str] = mapped_column(String(30))
    payment_date: Mapped[date] = mapped_column(Date)
    reference: Mapped[str | None] = mapped_column(String(100), default=None)
    notes: Mapped[str | None] = mapped_column(Text, default=None)
    # Caller-supplied dedupe key (#365): a gateway module / the agent tool /
    # the public API retrying ``record_payment`` gets the existing row back
    # instead of a second payment. Unique per clinic when not null.
    idempotency_key: Mapped[str | None] = mapped_column(String(100), default=None)

    # GitHub #182: native-currency amount earmarked by another module
    # (billing, for a `pending` credit-note settlement portion) for a
    # refund that hasn't executed yet. `refund_payment`'s cap folds this
    # in alongside `already_refunded` so an ordinary direct refund can't
    # consume headroom a pending commitment is counting on. Payments
    # owns and reads this column; billing writes it (payments must never
    # import billing — ADR 0010) via the `Payment` row it already loads.
    reserved_amount: Mapped[Decimal] = mapped_column(
        Numeric(13, 3), default=Decimal("0"), server_default=text("0")
    )

    recorded_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))

    # Relationships
    clinic: Mapped["Clinic"] = relationship(foreign_keys=[clinic_id])
    patient: Mapped["Patient"] = relationship()
    recorder: Mapped["User"] = relationship(foreign_keys=[recorded_by])
    allocations: Mapped[list["PaymentAllocation"]] = relationship(
        back_populates="payment",
        cascade="all, delete-orphan",
        order_by="PaymentAllocation.created_at",
    )
    refunds: Mapped[list["Refund"]] = relationship(
        back_populates="payment",
        order_by="Refund.refunded_at.desc()",
    )

    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_payments_amount_positive"),
        CheckConstraint(
            "base_currency_equivalent > 0", name="ck_payments_base_equivalent_positive"
        ),
        CheckConstraint(
            "fx_rate_applied IS NULL OR fx_rate_applied > 0", name="ck_payments_fx_rate_positive"
        ),
        Index("idx_payments_clinic_patient", "clinic_id", "patient_id"),
        Index("idx_payments_clinic_date", "clinic_id", "payment_date"),
        Index("idx_payments_clinic_method", "clinic_id", "method"),
        Index("idx_payments_clinic_batch", "clinic_id", "collection_batch_id"),
        Index(
            "uq_payments_clinic_idempotency",
            "clinic_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
    )


class PaymentAllocation(Base, TimestampMixin):
    """How a payment is distributed across targets.

    Targets in v1:
    - ``budget``    — line is bound to a specific accepted budget. Used
      for anticipos and partial cobros on treatments-in-progress.
    - ``on_account``— patient credit balance with no specific budget.
      Reassignable later when an invoice is issued.

    Allocations to a specific Invoice live in the billing module's
    ``invoice_payments`` table — that link sits on the billing side so
    payments does not have to depend on billing.

    SET-01 (financial architecture program F4): an ``on_account`` row may
    additionally be earmarked for one specific *future* budget via
    ``reserved_for_budget_id`` — e.g. a deposit collected against a quote
    that hasn't produced any invoice yet. A reserved row is excluded from
    "Available Unrestricted Credit" (``billing.PatientReceivableService
    .get_patient_receivable``) until its named budget is actually billed:
    at that point billing's ``payment_bridge`` converts it into a plain
    ``target_type='budget'`` row (see ``release_reserved_advances_for_
    budget`` in ``workflow.py``), which is what makes the existing,
    already-proven FIFO sweep (``payment_bridge.sweep_budget_into_invoice``)
    pick it up — no second, parallel FIFO mechanism. Deliberately a single
    nullable FK rather than a separate persisted boolean flag: the two
    would only ever need to agree with each other, so there is nothing a
    second column would add except a way for them to drift apart — see
    the ``is_reserved`` property below for the boolean view.
    """

    __tablename__ = "payment_allocations"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)
    payment_id: Mapped[UUID] = mapped_column(
        ForeignKey("payments.id", ondelete="CASCADE"), index=True
    )

    target_type: Mapped[str] = mapped_column(String(20))
    # FK to budgets is nullable — null when target_type == 'on_account'.
    # Stored as ``budget_id`` (not ``target_id``) so the database can
    # enforce referential integrity directly. The CHECK below couples
    # the two columns so callers can't silently corrupt state.
    budget_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("budgets.id", ondelete="RESTRICT"), nullable=True, default=None, index=True
    )

    # SET-01 — only ever set alongside target_type == 'on_account'; see
    # the class docstring. Cleared the moment the row is converted to a
    # real budget allocation.
    reserved_for_budget_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("budgets.id", ondelete="RESTRICT"), nullable=True, default=None, index=True
    )

    amount: Mapped[Decimal] = mapped_column(Numeric(13, 3))  # GitHub #10, DF-09 CUR-DB

    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))

    # Relationships
    clinic: Mapped["Clinic"] = relationship(foreign_keys=[clinic_id])
    payment: Mapped["Payment"] = relationship(back_populates="allocations")
    budget: Mapped["Budget | None"] = relationship(foreign_keys=[budget_id])
    reserved_for_budget: Mapped["Budget | None"] = relationship(
        foreign_keys=[reserved_for_budget_id]
    )
    creator: Mapped["User"] = relationship(foreign_keys=[created_by])

    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_alloc_amount_positive"),
        CheckConstraint(
            "(target_type = 'budget' AND budget_id IS NOT NULL) "
            "OR (target_type = 'on_account' AND budget_id IS NULL)",
            name="ck_alloc_target_consistency",
        ),
        CheckConstraint(
            "(target_type = 'on_account') OR (reserved_for_budget_id IS NULL)",
            name="ck_alloc_reserved_on_account_only",
        ),
        Index("idx_alloc_payment", "payment_id"),
        Index("idx_alloc_clinic_budget", "clinic_id", "budget_id"),
        Index("idx_alloc_reserved_for_budget", "clinic_id", "reserved_for_budget_id"),
    )

    @property
    def target_id(self) -> UUID | None:
        """Public accessor over the heterogeneous target reference."""
        if self.target_type == "budget":
            return self.budget_id
        return None

    @property
    def is_reserved(self) -> bool:
        """SET-01: true for an on-account row earmarked for a future budget."""
        return self.reserved_for_budget_id is not None


class Refund(Base, TimestampMixin):
    """Partial or full reversal of a payment.

    A full reversal is just ``Refund(amount=payment.amount)`` — there is
    no separate ``is_voided`` flag. ``Σ Refund.amount per payment`` must
    stay ``≤ Payment.amount`` (invariant enforced in the service).
    """

    __tablename__ = "refunds"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)
    payment_id: Mapped[UUID] = mapped_column(
        ForeignKey("payments.id", ondelete="RESTRICT"), index=True
    )

    amount: Mapped[Decimal] = mapped_column(Numeric(13, 3))  # GitHub #10, DF-09 CUR-DB
    method: Mapped[str] = mapped_column(String(30))  # may differ from original payment method
    reason_code: Mapped[str] = mapped_column(String(30))
    reason_note: Mapped[str | None] = mapped_column(Text, default=None)

    refunded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    refunded_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))

    # Relationships
    clinic: Mapped["Clinic"] = relationship(foreign_keys=[clinic_id])
    payment: Mapped["Payment"] = relationship(back_populates="refunds")
    refunder: Mapped["User"] = relationship(foreign_keys=[refunded_by])

    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_refund_amount_positive"),
        Index("idx_refund_payment", "payment_id"),
        Index("idx_refund_clinic_date", "clinic_id", "refunded_at"),
    )


class PatientEarnedEntry(Base, TimestampMixin):
    """Denormalized ledger of treatments performed on a patient.

    Populated by event handlers reacting to
    ``odontogram.treatment.performed`` (one row, ``source_session_id``
    NULL) and ``treatment_plan.item_session_completed`` (one row per
    session). A treatment is booked by exactly one of the two paths:
    the composite unique constraint plus the partial NULL index make
    every insert idempotent, and the publishers guarantee exclusivity
    (plan finalization suppresses ``unit_price``; odontogram-first
    completion cancels the item's pending sessions).

    No FK to ``treatments`` or ``catalog_items`` — payments must not
    depend on those modules. Values are snapshots from the event
    payload.
    """

    __tablename__ = "patient_earned_entries"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)
    patient_id: Mapped[UUID] = mapped_column(ForeignKey("patients.id"), index=True)

    treatment_id: Mapped[UUID] = mapped_column(UUID(as_uuid=True))  # no FK on purpose
    catalog_item_id: Mapped[UUID | None] = mapped_column(UUID(as_uuid=True), default=None)
    # When set, this entry is one session of a multi-session treatment.
    # Idempotency key becomes (treatment_id, source_session_id); leaving
    # NULL preserves the single-session legacy behaviour.
    source_session_id: Mapped[UUID | None] = mapped_column(
        UUID(as_uuid=True), default=None, index=True
    )
    # Optional human-readable label captured from the session (e.g.
    # "Toma de medidas"). Snapshotted so the timeline can render
    # without re-querying treatment_plan.
    description: Mapped[str | None] = mapped_column(String(160), default=None)
    amount: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    # DIR-01 (financial architecture program F3): the tax rate frozen
    # at the moment this treatment was priced (odontogram's own
    # `Treatment.vat_rate_snapshot`) — carried through the event
    # payload so a direct invoice-from-this-entry link (billing's
    # `InvoiceItem.earned_entry_id`) preserves the rate that actually
    # applied, never re-deriving it from a catalog item that may have
    # since changed. `NULL` for session-keyed entries (not yet
    # plumbed) and for any entry predating this column — an eventual
    # invoice line falls back to 0% in that case, the same convention
    # a manual line with no VAT info already uses. No FK to
    # `catalog_item_id`/VatType on purpose, same reasoning as
    # `treatment_id`/`catalog_item_id` above — payments must not
    # depend on catalog.
    # Numeric(6, 3), not (5, 3) (GitHub #9, DF-08 FIN-14 follow-up): see
    # catalog's CLAUDE.md for why 100 didn't fit the narrower precision.
    vat_rate: Mapped[Decimal | None] = mapped_column(Numeric(6, 3), default=None)
    performed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    professional_id: Mapped[UUID | None] = mapped_column(UUID(as_uuid=True), default=None)
    source_event: Mapped[str] = mapped_column(String(50))
    # FIN-13 (financial architecture program F3/§4): set on a
    # compensating entry created in reaction to
    # `odontogram.treatment.reversed` — points at the original entry it
    # negates. Self-referencing, so no new cross-module coupling. NULL
    # on every normal entry (the overwhelming majority). A compensating
    # entry deliberately shares its original's `treatment_id`/
    # `source_session_id` — see the two partial-index WHERE clauses
    # below, both narrowed to `reverses_entry_id IS NULL` specifically
    # so the compensating row isn't rejected as a duplicate of the
    # entry it's reversing.
    reverses_entry_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("patient_earned_entries.id"), default=None
    )

    clinic: Mapped["Clinic"] = relationship(foreign_keys=[clinic_id])
    patient: Mapped["Patient"] = relationship()

    __table_args__ = (
        # Note: amount may be negative. Gesdén stores credit-note style
        # corrections (``Nota Económica``) as negative ``TtosMed.Importe``
        # rows that the migration importer needs to land so the patient
        # ledger reconciles with the source. Event-driven publishers
        # still emit positive amounts in normal flow. A FIN-13
        # compensating entry is also legitimately negative, via this
        # same `amount` column — it is not a distinct representation.
        #
        # Both idempotency guards below apply only to original entries
        # (`reverses_entry_id IS NULL`) — a compensating entry shares
        # its original's (treatment_id, source_session_id) on purpose,
        # and "at most one compensating entry per original" is enforced
        # one layer up, by odontogram's own
        # `uq_treatment_reversal_treatment` (exactly one reversal per
        # treatment).
        Index(
            "uq_earned_treatment_session",
            "treatment_id",
            "source_session_id",
            unique=True,
            postgresql_where=text("reverses_entry_id IS NULL"),
        ),
        # Postgres treats NULLs as distinct in a plain unique constraint,
        # so the legacy single-session path (source_session_id IS NULL)
        # needs its own partial index to stay idempotent.
        Index(
            "uq_earned_treatment_null_session",
            "treatment_id",
            unique=True,
            postgresql_where=text("source_session_id IS NULL AND reverses_entry_id IS NULL"),
        ),
        # At most one compensating entry per original — a plain
        # (non-partial) unique index is enough, since Postgres treats
        # every NULL as distinct: the overwhelming majority of rows
        # (reverses_entry_id IS NULL) never collide with each other.
        Index("uq_earned_entry_reverses", "reverses_entry_id", unique=True),
        Index("idx_earned_clinic_patient", "clinic_id", "patient_id"),
        Index("idx_earned_clinic_performed", "clinic_id", "performed_at"),
    )


class PaymentHistory(Base):
    """Audit log for payment lifecycle changes."""

    __tablename__ = "payment_history"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)
    payment_id: Mapped[UUID] = mapped_column(
        ForeignKey("payments.id", ondelete="CASCADE"), index=True
    )

    action: Mapped[str] = mapped_column(String(30))  # created|allocated|reallocated|refunded
    changed_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    previous_state: Mapped[dict | None] = mapped_column(JSONB, default=None)
    new_state: Mapped[dict | None] = mapped_column(JSONB, default=None)

    notes: Mapped[str | None] = mapped_column(Text, default=None)

    clinic: Mapped["Clinic"] = relationship()
    payment: Mapped["Payment"] = relationship()
    user: Mapped["User"] = relationship()

    __table_args__ = (
        Index("idx_payment_history_payment", "payment_id"),
        Index("idx_payment_history_clinic_changed", "clinic_id", "changed_at"),
    )
