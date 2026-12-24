"""Schemas for treasury."""

from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class AccountCreate(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    kind: Literal["cash", "bank"] = "cash"
    # max_digits=13, decimal_places=3 matches TreasuryAccount.opening_balance's own
    # Numeric(13, 3) column (widened from (12, 2) in tre_0006 for 3-decimal
    # currencies like KWD/BHD/OMR) — this field's only job is to stop rejecting a
    # value the DATABASE can legitimately hold. It is deliberately NOT
    # currency-aware: at validation time there is no account row yet, so this
    # schema cannot know whether 3 decimals is actually correct for the
    # currency being used. The real, per-currency rounding (e.g. still 2
    # decimals for USD) is applied afterward by TreasuryService.create_account's
    # already-fixed quantize-to-minor_unit logic (5b7cec37) — this field and
    # that service method have two different, complementary jobs.
    opening_balance: Decimal = Field(default=Decimal("0"), ge=0, max_digits=13, decimal_places=3)


class AccountUpdate(BaseModel):
    """All-optional: PATCH semantics with exclude_unset (M4).

    Both fields are ``NOT NULL`` columns (GitHub #175): the ``| None``
    default here means "omitted, leave unchanged," never "clear this
    field." An explicit ``null`` previously reached
    ``TreasuryService.update_account`` and hit a NOT NULL violation at
    flush time, which the service's own except block then mis-reported
    as "An account with this name already exists" (409) even for the
    unrelated ``is_active`` field — see that method's own fix.
    """

    name: str | None = Field(default=None, min_length=1, max_length=60)
    is_active: bool | None = None

    @model_validator(mode="before")
    @classmethod
    def _reject_explicit_null(cls, data: object) -> object:
        if isinstance(data, dict):
            for field in ("name", "is_active"):
                if field in data and data[field] is None:
                    raise ValueError(f"{field} cannot be set to null — omit it to leave unchanged")
        return data


class AccountResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    kind: str
    opening_balance: Decimal
    is_active: bool
    balance: Decimal = Decimal("0")
    # Task 11 (F6): surfaced so a client can render/consume routing state
    # (eligible-accounts list, set-default confirmation) without a second
    # round trip. Nullable currency mirrors the column itself (an account
    # created before currency reconciliation may have none yet).
    currency: str | None = None
    is_default: bool = False


class TransferRequest(BaseModel):
    from_account_id: UUID
    to_account_id: UUID
    # max_digits=13, decimal_places=3, le=9999999999.999 matches
    # TreasuryEntry.amount's own Numeric(13, 3) column (widened from (12, 2) in
    # tre_0006 for 3-decimal currencies like KWD/BHD/OMR) — this field's only
    # job is to stop rejecting a value the DATABASE can legitimately hold. It
    # is deliberately NOT currency-aware: at validation time the two accounts
    # aren't loaded yet, so this schema cannot know whether 3 decimals is
    # actually correct for either leg's currency. The real, per-currency
    # rounding (e.g. still 2 decimals for USD) is applied afterward by
    # TreasuryService.transfer's already-fixed quantize-to-minor_unit logic
    # (8017700f) — this field and that service method have two different,
    # complementary jobs.
    amount: Decimal = Field(gt=0, le=Decimal("9999999999.999"), max_digits=13, decimal_places=3)
    memo: str | None = Field(default=None, max_length=500)
    at: datetime | None = None
    # Retry-safe transfer (GitHub #193): same key => the original two
    # legs are returned. Capped shorter than payments' 100 to leave room
    # for the ":out"/":in" suffix derived in TreasuryService.transfer.
    idempotency_key: str | None = Field(default=None, max_length=94)
    # F6 Task 27: required when from/to accounts' currencies differ,
    # rejected otherwise — TreasuryService.transfer's own 422s enforce
    # this (the two accounts aren't loaded yet at schema-validation
    # time, so this field can't know which case applies). Numeric(18, 6)
    # matches TreasuryEntry.fx_rate's own column precision exactly
    # (tre_0009) — an exchange rate needs wider precision than a money
    # amount's Numeric(13, 3).
    fx_rate: Decimal | None = Field(default=None, gt=0, max_digits=18, decimal_places=6)


class CorrectionRequest(BaseModel):
    # max_digits=13, decimal_places=3, le=9999999999.999 matches
    # TreasuryEntry.amount's own Numeric(13, 3) column (widened from (12, 2) in
    # tre_0006 for 3-decimal currencies like KWD/BHD/OMR) — this field's only
    # job is to stop rejecting a value the DATABASE can legitimately hold. It
    # is deliberately NOT currency-aware: at validation time the account isn't
    # loaded yet, so this schema cannot know whether 3 decimals is actually
    # correct for that account's currency. The real, per-currency rounding
    # (e.g. still 2 decimals for USD) is applied afterward by
    # TreasuryService.correct's already-fixed quantize-to-minor_unit logic
    # (8017700f) — this field and that service method have two different,
    # complementary jobs.
    amount: Decimal = Field(gt=0, le=Decimal("9999999999.999"), max_digits=13, decimal_places=3)
    direction: Literal["in", "out"]
    memo: str = Field(min_length=1, max_length=500)
    at: datetime | None = None
    idempotency_key: str | None = Field(default=None, max_length=100)


class EntryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    account_id: UUID
    group_id: UUID
    kind: str
    amount: Decimal
    at: datetime
    memo: str | None
    created_by: UUID | None = None
    # F6 Task 27: a cross-currency transfer's own leg carries the OTHER
    # currency's rate/amount on itself (tre_0009's own schema comment) —
    # None for every same-currency entry (every kind before this task).
    fx_rate: Decimal | None = None
    counter_amount: Decimal | None = None
    counter_currency: str | None = None
    # F6 Task 33: `status` ('pending'|'confirmed') has existed on the
    # model since tre_0006 but was never serialized here — a real,
    # pre-existing gap this task's own settlement-confirm UI needs
    # closed: picking which entries are eligible to settle structurally
    # requires knowing which ones are still `pending` (the backend's own
    # `confirm_settlement` validates this independently regardless; this
    # field only lets the UI present sensible candidates, never the
    # authoritative check).
    status: str = "confirmed"


class SettlementSelection(BaseModel):
    """One ``(source_entry_id, amount)`` pair from a card settlement's
    selections list — ``SettlementService.confirm_settlement`` takes
    these as plain tuples; this is their HTTP-layer representation
    (F6 Task 19)."""

    source_entry_id: UUID
    amount: Decimal = Field(gt=0, le=Decimal("9999999999.999"), max_digits=13, decimal_places=3)


class SettlementConfirmRequest(BaseModel):
    # Capped shorter than the column's own 100 (CardSettlement
    # .idempotency_key) to leave room for the longest derived leg
    # suffix confirm_settlement appends (":clearing_net"/":clearing_fee",
    # 13 chars) — same reasoning as TransferRequest.idempotency_key's own
    # 94-char cap for its shorter ":out"/":in" suffixes.
    idempotency_key: str = Field(min_length=1, max_length=87)
    card_clearing_account_id: UUID
    bank_account_id: UUID
    selections: list[SettlementSelection] = Field(min_length=1)
    # max_digits=13, decimal_places=3 matches TreasuryEntry.amount's own
    # Numeric(13, 3) column, same reasoning as every other money field in
    # this file — not currency-aware at validation time, the service
    # layer still does the real per-currency rounding.
    fee_amount: Decimal = Field(ge=0, le=Decimal("9999999999.999"), max_digits=13, decimal_places=3)


class SettlementResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    card_clearing_account_id: UUID
    bank_account_id: UUID
    currency: str
    gross_amount: Decimal
    fee_amount: Decimal
    net_amount: Decimal
    status: str
    settled_at: datetime
    confirmed_by: UUID
    reversed_amount: Decimal
    fee_reversed_amount: Decimal
    reversal_type: str | None = None
    reversal_reason: str | None = None
    reversed_at: datetime | None = None
    reversed_by: UUID | None = None


class SettlementReverseRequest(BaseModel):
    """Body for ``POST /settlements/{id}/reverse`` (F6 Task 19).

    ``reversal_type`` has no default — deliberately required at this
    layer too, not just in ``SettlementService.reverse_settlement``'s own
    signature, so a caller can never reach the service with an inferred
    value (Task 19's own brief names this explicitly as a required test).
    """

    # Same 87-char budget reasoning as SettlementConfirmRequest.idempotency_key
    # above, sized for the longer of the two derived suffixes
    # (":reversal_out", 13 chars).
    reversal_idempotency_key: str = Field(min_length=1, max_length=87)
    reversal_type: Literal["correction", "processor_reversal"]
    reason: str = Field(min_length=1, max_length=500)
    fee_was_incurred: bool | None = None
    fee_waived_amount: Decimal = Field(
        default=Decimal("0"), ge=0, le=Decimal("9999999999.999"), max_digits=13, decimal_places=3
    )


class SettlementReversalResponse(BaseModel):
    settlement: SettlementResponse
    reopened_amount: Decimal
    fee_reversed: Decimal
    partial: bool
    blocking_refund_ids: list[UUID]


class StatementPageResponse(BaseModel):
    """One cursor page of an account statement (GitHub #197).

    ``has_more`` is true when an older page exists — the client pages
    further into history by passing the id of the oldest entry already
    seen (the last one in ``entries``) as the next request's
    ``before_id``.
    """

    entries: list[EntryResponse]
    has_more: bool


class ReconciliationReportResponse(BaseModel):
    """Mirrors ``ReconciliationReport`` (F6 Task 28/29) — a plain
    evidence-gathering report, never itself a posting."""

    clinic_id: UUID
    currency_mismatch_evidence: bool
    manual_entries: list[EntryResponse]
    unposted_payments: list[UUID]
    unposted_refunds: list[UUID]
    unposted_expenses: list[UUID]
    defects: list[str]


class ReconciliationResolveRequest(BaseModel):
    """F6 Task 29. Validated against the real CHECK-constrained enums
    (``ReconciliationResolution``'s own ``item_type``/``resolution_type``
    columns) at the schema layer, not a free-form dict."""

    item_type: Literal[
        "account_currency", "unposted_payment", "unposted_expense", "unposted_refund"
    ]
    item_id: UUID
    resolution_type: Literal["confirmed_currency", "marked_already_settled", "flagged_unresolvable"]
    reason: str = Field(min_length=1, max_length=1000)
    idempotency_key: str = Field(min_length=1, max_length=100)


class ReconciliationResolutionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    clinic_id: UUID
    item_type: str
    item_id: UUID
    resolution_type: str
    resolved_by: UUID | None
    resolved_at: datetime
    reason: str
