"""Payments module Pydantic schemas for API request/response."""

from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

PaymentMethod = Literal[
    "cash", "card", "bank_transfer", "direct_debit", "insurance", "upi", "netbanking", "other"
]
AllocationTarget = Literal["budget", "on_account"]
RefundReason = Literal[
    "duplicate", "overpaid", "treatment_cancelled", "dispute", "other", "payment_returned"
]
# F6 Task 16 — must stay in sync with staged_collection.STAGED_COLLECTION_METHODS,
# same "closed list kept in sync with the model/service-layer constant"
# convention this module already uses for PaymentMethod/PAYMENT_METHODS and
# RefundReason/REFUND_REASON_CODES (see payments/CLAUDE.md's gotchas).
StagedCollectionMethod = Literal["bank_transfer", "direct_debit"]
StagedCollectionStatus = Literal["pending", "confirmed", "cancelled"]


# --- Briefs ---------------------------------------------------------------


class UserBrief(BaseModel):
    id: UUID
    first_name: str
    last_name: str

    model_config = ConfigDict(from_attributes=True)


class PatientBrief(BaseModel):
    id: UUID
    first_name: str
    last_name: str

    model_config = ConfigDict(from_attributes=True)


# --- Allocation ----------------------------------------------------------


class AllocationCreate(BaseModel):
    target_type: AllocationTarget
    target_id: UUID | None = None  # required iff target_type == 'budget'
    amount: Decimal = Field(gt=0)
    # SET-01 (financial architecture program F4): only meaningful alongside
    # target_type == 'on_account' — earmarks this on-account money for one
    # specific future budget, excluded from Available Unrestricted Credit
    # until that budget is actually billed. See payments/models.py's
    # PaymentAllocation docstring.
    reserved_for_budget_id: UUID | None = None

    @model_validator(mode="after")
    def _check_target_id(self) -> "AllocationCreate":
        if self.target_type == "budget" and self.target_id is None:
            raise ValueError("target_id is required when target_type='budget'")
        if self.target_type == "on_account" and self.target_id is not None:
            raise ValueError("target_id must be null when target_type='on_account'")
        if self.target_type == "budget" and self.reserved_for_budget_id is not None:
            raise ValueError("reserved_for_budget_id is only valid when target_type='on_account'")
        return self


class AllocationResponse(BaseModel):
    id: UUID
    target_type: str
    target_id: UUID | None = None
    amount: Decimal
    created_at: datetime
    created_by: UUID
    method: str | None = None
    reserved_for_budget_id: UUID | None = None
    is_reserved: bool = False

    model_config = ConfigDict(from_attributes=True)

    @classmethod
    def from_model(cls, alloc) -> "AllocationResponse":
        return cls(
            id=alloc.id,
            target_type=alloc.target_type,
            target_id=alloc.budget_id if alloc.target_type == "budget" else None,
            amount=alloc.amount,
            created_at=alloc.created_at,
            created_by=alloc.created_by,
            method=alloc.payment.method if alloc.payment else None,
            reserved_for_budget_id=alloc.reserved_for_budget_id,
            is_reserved=alloc.is_reserved,
        )


# --- Payment -------------------------------------------------------------


class PaymentCreate(BaseModel):
    patient_id: UUID
    amount: Decimal = Field(gt=0)
    # CUR-04 (financial architecture program F4): explicit currency
    # selection — None (default) resolves to the clinic's own effective
    # currency in the router (effective_currency(ctx.clinic)), which can
    # itself already be the organization's secondary currency (a
    # clinic-level override, independent of this field). Either way,
    # allocations are expressed in the organization's base currency (the
    # converted equivalent), never in the nominal collected currency -
    # the service layer is what resolves and validates that sum, since it
    # needs the organization's configured exchange rate, which this
    # schema has no access to. GitHub #157: a prior version of this
    # schema only deferred that validation to the service layer when
    # `currency` was explicitly set, and separately enforced `allocations
    # == amount` itself whenever it was omitted - wrongly assuming
    # "omitted" means "already the base currency." Removed entirely
    # (see below) rather than duplicating record_payment's own, already-
    # unconditional check.
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    method: PaymentMethod
    payment_date: date = Field(default_factory=date.today)
    reference: str | None = Field(default=None, max_length=100)
    notes: str | None = None
    allocations: list[AllocationCreate] = Field(min_length=1)
    # Retry-safe create (#365): same key ⇒ the original payment is returned.
    idempotency_key: str | None = Field(default=None, max_length=100)
    # F6 Task 16: required for method in STAGED_COLLECTION_METHODS (bank_transfer/
    # direct_debit) — the id of a StagedCollection row already claimed via
    # POST /staged-collections, now being confirmed. record_payment itself
    # is the authoritative validator (rejects a missing id for a staged
    # method, and rejects a stray one for any other method) — this field
    # just plumbs it through.
    pending_collection_id: UUID | None = Field(default=None)

    @field_validator("reference", "notes", mode="before")
    @classmethod
    def _empty_to_none(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        return v or None

    # No schema-level allocation-sum check: record_payment's own
    # unconditional check against the resolved base_currency_equivalent
    # (never just the nominal `amount`) is the single authoritative
    # source for this invariant regardless of whether `currency` was
    # explicit - see the field comment above and GitHub #157.


class PaymentReallocate(BaseModel):
    allocations: list[AllocationCreate] = Field(min_length=1)


# --- Staged collections (F6 Task 16) --------------------------------------


class StagedCollectionCreate(BaseModel):
    """``POST /staged-collections`` — claim a bank_transfer/direct_debit
    collection as pending. See ``staged_collection.claim()``'s own
    docstring for the idempotency-replay content-match rule.
    """

    patient_id: UUID
    method: StagedCollectionMethod
    amount: Decimal = Field(gt=0)
    # None resolves to the clinic's own effective currency in the router —
    # same convention as PaymentCreate.currency.
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    allocations: list[AllocationCreate] = Field(min_length=1)
    idempotency_key: str | None = Field(default=None, max_length=100)


class StagedCollectionResponse(BaseModel):
    id: UUID
    clinic_id: UUID
    patient_id: UUID
    method: str
    amount: Decimal
    currency: str
    allocations: list[dict]
    status: StagedCollectionStatus
    claimed_at: datetime
    claimed_by: UUID
    confirmed_payment_id: UUID | None = None
    confirmed_at: datetime | None = None
    cancelled_by: UUID | None = None
    cancelled_at: datetime | None = None
    # F6 Task 32 (staged-collections list screen) needs a display name;
    # claim()/cancel() don't eager-load the relationship (their caller
    # only ever needs the row they just mutated), so `from_model` below
    # — not a bare `model_validate(staged)` — is the one place that
    # decides whether `.patient` is ever touched at all, avoiding a
    # lazy-load crash under AsyncSession on those two call sites.
    patient: PatientBrief | None = None

    model_config = ConfigDict(from_attributes=True)

    @classmethod
    def from_model(cls, staged, *, include_patient: bool = False) -> "StagedCollectionResponse":
        return cls(
            id=staged.id,
            clinic_id=staged.clinic_id,
            patient_id=staged.patient_id,
            method=staged.method,
            amount=staged.amount,
            currency=staged.currency,
            allocations=staged.allocations,
            status=staged.status,
            claimed_at=staged.claimed_at,
            claimed_by=staged.claimed_by,
            confirmed_payment_id=staged.confirmed_payment_id,
            confirmed_at=staged.confirmed_at,
            cancelled_by=staged.cancelled_by,
            cancelled_at=staged.cancelled_at,
            patient=PatientBrief.model_validate(staged.patient) if include_patient else None,
        )


class PaymentResponse(BaseModel):
    id: UUID
    clinic_id: UUID
    patient_id: UUID
    amount: Decimal
    currency: str
    # CUR-04 — null when currency already is the organization's base
    # currency (every payment before this feature, and most after it).
    fx_rate_applied: Decimal | None = None
    base_currency_equivalent: Decimal = Decimal("0")
    # §11 — shared by every Payment row from one mixed-currency checkout.
    collection_batch_id: UUID | None = None
    method: str
    payment_date: date
    reference: str | None = None
    notes: str | None = None
    recorded_by: UUID
    created_at: datetime
    updated_at: datetime

    allocations: list[AllocationResponse] = []
    refunded_total: Decimal = Decimal("0")  # Σ refund amounts (cached)
    net_amount: Decimal = Decimal("0")  # amount - refunded_total
    recorder: UserBrief | None = None
    patient: PatientBrief | None = None

    model_config = ConfigDict(from_attributes=True)

    @classmethod
    def from_model(cls, payment) -> "PaymentResponse":
        refunded = sum((r.amount for r in (payment.refunds or [])), Decimal("0"))
        return cls(
            id=payment.id,
            clinic_id=payment.clinic_id,
            patient_id=payment.patient_id,
            amount=payment.amount,
            currency=payment.currency,
            fx_rate_applied=payment.fx_rate_applied,
            base_currency_equivalent=payment.base_currency_equivalent,
            collection_batch_id=payment.collection_batch_id,
            method=payment.method,
            payment_date=payment.payment_date,
            reference=payment.reference,
            notes=payment.notes,
            recorded_by=payment.recorded_by,
            created_at=payment.created_at,
            updated_at=payment.updated_at,
            allocations=[AllocationResponse.from_model(a) for a in payment.allocations],
            refunded_total=refunded,
            net_amount=payment.amount - refunded,
            recorder=UserBrief.model_validate(payment.recorder) if payment.recorder else None,
            patient=PatientBrief.model_validate(payment.patient) if payment.patient else None,
        )


# --- Mixed-currency checkout (§11, financial architecture program F4) ----


class CheckoutPortionCreate(BaseModel):
    """One currency/method portion of a mixed-currency checkout."""

    amount: Decimal = Field(gt=0)
    currency: str = Field(min_length=3, max_length=3)
    method: PaymentMethod
    allocations: list[AllocationCreate] = Field(min_length=1)
    reference: str | None = Field(default=None, max_length=100)
    notes: str | None = None


class MixedCurrencyCheckoutCreate(BaseModel):
    patient_id: UUID
    portions: list[CheckoutPortionCreate] = Field(min_length=2)
    payment_date: date = Field(default_factory=date.today)
    # Retry-safe checkout (GitHub #171): same key => the original batch of
    # payments is returned. Capped shorter than PaymentCreate.idempotency_key
    # (100) to leave room for the per-portion ":{i}" suffix derived in
    # workflow.record_mixed_currency_checkout.
    idempotency_key: str | None = Field(default=None, max_length=90)


class MixedCurrencyCheckoutResponse(BaseModel):
    collection_batch_id: UUID
    payments: list[PaymentResponse]


# --- Refund --------------------------------------------------------------


class RefundCreate(BaseModel):
    amount: Decimal = Field(gt=0)
    method: PaymentMethod
    reason_code: RefundReason
    reason_note: str | None = None

    @field_validator("reason_note", mode="before")
    @classmethod
    def _empty_to_none(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        return v or None


class RefundResponse(BaseModel):
    id: UUID
    payment_id: UUID
    amount: Decimal
    method: str
    reason_code: str
    reason_note: str | None = None
    refunded_at: datetime
    refunded_by: UUID
    refunder: UserBrief | None = None

    model_config = ConfigDict(from_attributes=True)


# --- Ledger --------------------------------------------------------------


class LedgerEntry(BaseModel):
    """A single row in the patient timeline (payment, refund, earned).

    For ``earned`` entries we additionally surface the linked
    treatment's catalog name, lifecycle status and performing
    professional. The clinical context lives on different tables
    (``odontogram.treatments`` ↔ ``catalog.treatment_catalog_items``
    ↔ ``auth.users``), so the timeline aggregator joins them once
    rather than letting the UI fan out a request per row.
    """

    entry_type: Literal["payment", "refund", "earned"]
    occurred_at: datetime
    amount: Decimal  # positive for payment/earned, negative for refund
    reference_id: UUID
    description: str | None = None

    # Payment-only. The frozen organization-base-currency equivalent
    # (CUR-04) — GitHub #184: `reallocate_payment` requires new
    # allocations to sum to exactly this, never the native `amount`
    # above (which is in whatever currency the payment was actually
    # collected in). The frontend reallocation action must read this
    # field, not `amount`, or a non-base-currency payment's reallocation
    # is rejected (or worse, silently wrong before CUR-04's own
    # exactness check). None for refund/earned rows — a refund
    # deliberately keeps using native tender (see PatientPaymentsPanel's
    # own refund action).
    base_currency_equivalent: Decimal | None = None

    # Payment-only (GitHub #189). Set when this payment has an on-account
    # allocation reserved (SET-01) for a future budget — lets the UI show
    # which payments are earmarked and offer a release action, without a
    # separate round-trip. `None` once released or for a plain allocation.
    reserved_for_budget_id: UUID | None = None
    reserved_amount: Decimal | None = None

    # Earned-only enrichment. None for payment/refund rows.
    treatment_id: UUID | None = None
    treatment_name: str | None = None
    treatment_status: str | None = None  # planned | performed | …
    professional_id: UUID | None = None
    professional_name: str | None = None


class PatientLedger(BaseModel):
    patient_id: UUID
    currency: str
    total_paid: Decimal  # Σ payments − Σ refunds
    total_earned: Decimal  # Σ earned entries (net clinical production, ex-tax)
    # FIN-01 (financial architecture program F4): tax-inclusive total —
    # each entry's own frozen vat_rate applied (zeroed when the org has
    # taxation disabled), summed. What `patient_credit`/`clinic_receivable`
    # actually compare against net payments — never `total_earned` above,
    # which is net production, a distinct number by design (the four-number
    # receivable model never conflates the two).
    total_earned_gross: Decimal
    patient_credit: Decimal  # max(0, total_paid − total_earned_gross)
    clinic_receivable: Decimal  # max(0, total_earned_gross − total_paid)
    on_account_balance: Decimal  # Σ on_account allocations not yet reassigned
    # SET-01: the subset of on_account_balance earmarked for a future
    # budget (reserved_for_budget_id IS NOT NULL) — informational here;
    # billing.PatientReceivableService.get_patient_receivable is the
    # authoritative place this is actually excluded from spendable credit.
    reserved_advance: Decimal = Decimal("0")
    timeline: list[LedgerEntry] = []


# --- Reports -------------------------------------------------------------


class PaymentsSummary(BaseModel):
    period_start: date
    period_end: date
    currency: str
    total_collected: Decimal
    total_refunded: Decimal
    net_collected: Decimal
    patient_credit_total: Decimal
    clinic_receivable_total: Decimal
    refund_ratio: float
    payment_count: int
    refund_count: int


class MethodBreakdown(BaseModel):
    method: str
    total: Decimal
    count: int


class ProfessionalBreakdown(BaseModel):
    professional_id: UUID | None = None
    professional_name: str | None = None
    total_earned: Decimal
    count: int


class AgingBucket(BaseModel):
    label: str  # "0-30", "31-60", "61-90", "90+"
    total: Decimal
    patient_count: int


class AgingBuckets(BaseModel):
    currency: str
    buckets: list[AgingBucket]


class RefundsReport(BaseModel):
    period_start: date
    period_end: date
    currency: str
    total_refunded: Decimal
    refund_ratio: float
    by_reason: list[dict]  # {reason_code, total, count}
    by_method: list[MethodBreakdown]


class TrendPoint(BaseModel):
    bucket_start: date
    collected: Decimal
    refunded: Decimal
    net: Decimal


class PaymentsTrends(BaseModel):
    granularity: Literal["day", "week", "month", "year"]
    currency: str
    points: list[TrendPoint]


# --- Cross-module summary + filter endpoints ------------------------------
#
# These power the `/patients` and `/budgets` list pages without forcing
# those modules to depend on payments. See
# `docs/technical/payments/cross-module-summaries.md` for the contract
# and the off-books invariants the reviewer must verify.


BudgetPaymentStatus = Literal["unpaid", "partial", "paid"]


class BudgetSummaryByIds(BaseModel):
    """Per-budget payment summary (cell rendering on /budgets)."""

    collected: Decimal
    pending: Decimal
    payment_status: BudgetPaymentStatus


class BudgetSummariesByIds(BaseModel):
    summaries: dict[UUID, BudgetSummaryByIds]


class PatientSummaryByIds(BaseModel):
    """Per-patient summary (cell rendering on /patients).

    ``debt`` is computed strictly from ``earned − net_paid`` — pure
    payments axis. Never compared to invoiced totals.
    """

    total_paid: Decimal
    debt: Decimal
    on_account_balance: Decimal


class PatientSummariesByIds(BaseModel):
    summaries: dict[UUID, PatientSummaryByIds]


class BudgetIdsRequest(BaseModel):
    budget_ids: list[UUID] = Field(min_length=1, max_length=100)


class PatientIdsRequest(BaseModel):
    patient_ids: list[UUID] = Field(min_length=1, max_length=100)


class FilterIdsResponse(BaseModel):
    """Result of a cross-module filter resolution.

    Either ``budget_ids`` or ``patient_ids`` is populated depending on
    the endpoint. ``truncated`` is True when the candidate set exceeded
    the cap and the frontend should surface a warning.
    """

    budget_ids: list[UUID] | None = None
    patient_ids: list[UUID] | None = None
    truncated: bool = False
