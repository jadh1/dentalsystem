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
    """

    category: ExpenseCategory | None = None
    # Same precision widening as ExpenseCreate.amount above (exp_0005, F6 Task 21).
    amount: Decimal | None = Field(default=None, gt=0, max_digits=13, decimal_places=3)
    expense_date: date | None = None
    description: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="before")
    @classmethod
    def _reject_explicit_null_on_required_fields(cls, data: object) -> object:
        if isinstance(data, dict):
            for field in ("category", "amount", "expense_date"):
                if field in data and data[field] is None:
                    raise ValueError(f"{field} cannot be set to null — omit it to leave unchanged")
        return data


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
