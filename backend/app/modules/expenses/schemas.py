"""Pydantic schemas for the expenses module."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

ExpenseCategory = Literal[
    "rent",
    "utilities",
    "salaries",
    "supplies",
    "equipment",
    "insurance",
    "maintenance",
    "other",
]

# F6 Task 22: mirrors models.EXPENSE_METHODS — kept as a literal here
# (not imported) matching ExpenseCategory's own existing convention of
# a schema-local Literal paired with a models-level tuple of the same
# values.
ExpenseMethod = Literal["cash", "bank_transfer", "card", "check", "other"]

# F6 Task 22: mirrors models.EXPENSE_PAYMENT_STATUSES.
ExpensePaymentStatus = Literal["paid", "unpaid"]


class ExpenseCreate(BaseModel):
    category: ExpenseCategory
    # max_digits=13, decimal_places=3 matches Expense.amount's own
    # Numeric(13, 3) column (widened from (10, 2) in exp_0005, F6 Task 21,
    # same precedent as every other money column this program has
    # touched) — this field's only job is to stop rejecting a value the
    # DATABASE can legitimately hold. Found and fixed in the same task as
    # the migration itself, not deferred: leaving this schema at the old
    # (10, 2) bound would have made the widening unreachable from real
    # HTTP traffic, the exact gap this program already hit twice before
    # (treasury's AccountCreate/TransferRequest/CorrectionRequest).
    amount: Decimal = Field(gt=0, max_digits=13, decimal_places=3)
    expense_date: date
    description: str | None = Field(default=None, max_length=2000)
    # F6 Task 22. None resolves to "USD" in the service layer (root
    # CLAUDE.md's own "Default currency is USD, never EUR") — not a full
    # clinic-effective-currency lookup, which would need importing the
    # Clinic model into a service that's otherwise entirely
    # decimal/string plumbing; a reasonable, honest default rather than
    # a guess, same spirit as the migration's own backfill default.
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    method: ExpenseMethod = "other"
    # F6 Task 22: lets a clinic record a bill received but not yet paid.
    # 'paid' (the only behavior that existed before this task) publishes
    # EXPENSE_RECORDED immediately; 'unpaid' publishes nothing until a
    # later mark_paid call.
    payment_status: ExpensePaymentStatus = "paid"


class ExpenseUpdate(BaseModel):
    """PATCH semantics with ``exclude_unset`` — ``category``/``amount``/
    ``expense_date`` are all ``NOT NULL`` columns (GitHub #175): the
    ``| None`` default here means "omitted, leave unchanged," never
    "clear this field." An *explicit* ``null`` for one of the three
    previously sailed through to ``ExpenseService.update_expense`` and
    hit a NOT NULL violation at commit time — outside ``main.py``'s
    22001/22003 handling, so it fell through to the generic 500 handler
    instead of a clear 422. ``description`` is genuinely nullable in the
    DB and may still be explicitly cleared.

    **``payment_status``/``source_ref`` are deliberately not fields on
    this schema at all** (F6 Task 22, Global Constraints) — the former
    has its own dedicated, event-publishing transition
    (``mark_paid``/``paid_to_unpaid``) that a plain field assignment here
    would silently bypass; the latter is never user-settable under any
    circumstance.
    """

    category: ExpenseCategory | None = None
    # Same precision widening as ExpenseCreate.amount above (exp_0005, F6 Task 21).
    amount: Decimal | None = Field(default=None, gt=0, max_digits=13, decimal_places=3)
    expense_date: date | None = None
    description: str | None = Field(default=None, max_length=2000)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    method: ExpenseMethod | None = None

    @model_validator(mode="before")
    @classmethod
    def _reject_explicit_null_on_required_fields(cls, data: object) -> object:
        if isinstance(data, dict):
            for field in ("category", "amount", "expense_date", "currency", "method"):
                if field in data and data[field] is None:
                    raise ValueError(f"{field} cannot be set to null — omit it to leave unchanged")
        return data


class ExpenseCorrectionRequest(BaseModel):
    """Body for ``POST /expenses/{id}/corrections`` (F6 Task 22) — the
    audited counterpart to the plain PATCH above. ``reason`` is
    required and non-empty (mirrors ``ExpenseCorrection.reason``'s own
    ``CHECK reason != ''``, enforced again here so a request fails
    schema validation before ever reaching the service/DB). Every
    other field is optional — only the ones actually supplied become
    part of the correction's ``changes``.
    """

    category: ExpenseCategory | None = None
    amount: Decimal | None = Field(default=None, gt=0, max_digits=13, decimal_places=3)
    expense_date: date | None = None
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    method: ExpenseMethod | None = None
    description: str | None = Field(default=None, max_length=2000)
    reason: str = Field(min_length=1, max_length=1000)
    # Capped shorter than ExpenseCorrection.idempotency_key's own column
    # width (100) only incidentally matches here (no derived-suffix
    # budget needed, unlike treasury's settlement keys) — kept at the
    # same 100 the column allows.
    idempotency_key: str = Field(min_length=1, max_length=100)


class ExpenseCorrectionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    expense_id: UUID
    corrected_by: UUID | None
    corrected_at: datetime
    reason: str
    previous_amount: Decimal
    previous_expense_date: date
    previous_category: ExpenseCategory
    previous_currency: str
    previous_method: ExpenseMethod
    previous_payment_status: ExpensePaymentStatus
    previous_posting_reference: str | None


class ExpenseResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    clinic_id: UUID
    category: ExpenseCategory
    amount: Decimal
    expense_date: date
    description: str | None
    created_by: UUID | None
    created_at: datetime
    updated_at: datetime
    currency: str
    method: ExpenseMethod
    payment_status: ExpensePaymentStatus
    # Surfaced read-only (never a field on ExpenseCreate/ExpenseUpdate)
    # so a client can tell a system-generated row apart — e.g. to grey
    # out its own edit/delete controls — without guessing from absence.
    source_ref: str | None


class ExpenseMonthlyTotal(BaseModel):
    """One row of the monthly-total-by-category summary."""

    category: ExpenseCategory
    total: Decimal


class CsvRowError(BaseModel):
    row: int
    message: str


class ExpenseImportReport(BaseModel):
    """Dry-run validation or commit result for an expenses CSV upload."""

    total: int
    valid: int
    created: int
    errors: list[CsvRowError]


class ExpenseReceiptResponse(BaseModel):
    """F6 Task 26 — mirrors ``ExpenseResponse``'s own ``from_attributes`` shape."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    expense_id: UUID
    original_filename: str
    mime_type: str
    file_size: int
    uploaded_by: UUID
    created_at: datetime
