"""Expense entity — fixed/recurring office costs (rent, utilities, salaries, etc.)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base, TimestampMixin

EXPENSE_CATEGORIES = (
    "rent",
    "utilities",
    "salaries",
    "supplies",
    "equipment",
    "insurance",
    "maintenance",
    "other",
)

# F6 Task 21: how a clinic paid a vendor/rent/payroll — deliberately not
# payments.PAYMENT_METHODS (insurance/upi/netbanking describe how a
# *patient* pays the clinic, meaningless here).
EXPENSE_METHODS = ("cash", "bank_transfer", "card", "check", "other")

# F6 Task 21: every pre-existing row backfills to 'paid' (exp_0005) — there
# was no "recorded but not yet paid" concept before this column existed.
EXPENSE_PAYMENT_STATUSES = ("paid", "unpaid")


class Expense(Base, TimestampMixin):
    """A single office expense entry, tied to a clinic and a category."""

    __tablename__ = "expenses"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)
    category: Mapped[str] = mapped_column(String(20), index=True)
    # Numeric(13, 3), not (10, 2) — tre_0006-style widening (exp_0005, F6
    # Task 21): a 3-decimal currency (KWD/BHD/OMR) must not be silently
    # rounded.
    amount: Mapped[Decimal] = mapped_column(Numeric(13, 3))
    expense_date: Mapped[date] = mapped_column(Date, index=True)
    description: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # GitHub #192: retry-safe CSV import. A derived per-row key
    # (f"{caller_key}:{i}"), never a raw single-create idempotency key —
    # see ExpenseService.bulk_create. Unique per clinic via a partial
    # index (exp_0004); NULL (every non-import create) never collides.
    idempotency_key: Mapped[str | None] = mapped_column(String(100), default=None)
    # exp_0005, F6 Task 21. NOT NULL with a real default (root CLAUDE.md's
    # "Default currency is USD, never EUR") — every pre-existing row
    # backfills to a correct value in the same ALTER.
    currency: Mapped[str] = mapped_column(String(3), default="USD", server_default="USD")
    # exp_0005, F6 Task 21. 'other' (not a guess like 'cash') is the honest
    # backfill for every row recorded before this column existed — this
    # module has no way to know how a historical payment was actually made.
    method: Mapped[str] = mapped_column(String(20), default="other", server_default="other")
    # exp_0005, F6 Task 21. Every pre-existing row was, implicitly, already
    # paid — see EXPENSE_PAYMENT_STATUSES' own module-level comment.
    payment_status: Mapped[str] = mapped_column(String(10), default="paid", server_default="paid")
    # exp_0005, F6 Task 21. Tags a system-generated row created by this
    # module's own TREASURY_FEE_RECORDED/_ADJUSTED/_REVERSED subscriber
    # (Task 23) — e.g. f"settlement_fee:{settlement_id}". **Never accepted
    # on any public-facing schema** (ExpenseCreate/ExpenseUpdate) — the
    # only legal way to set this is that one internal event-handler code
    # path. `correct_expense`/`delete_expense`/`mark_paid` (Task 22) all
    # reject acting on a row where this is set, through the ordinary
    # user-facing endpoints.
    source_ref: Mapped[str | None] = mapped_column(String(100), default=None)

    __table_args__ = (
        Index(
            "uq_expenses_clinic_idempotency",
            "clinic_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index(
            "uq_expenses_clinic_source_ref",
            "clinic_id",
            "source_ref",
            unique=True,
            postgresql_where=text("source_ref IS NOT NULL"),
        ),
        CheckConstraint(
            "method IN ('cash', 'bank_transfer', 'card', 'check', 'other')",
            name="ck_expenses_method",
        ),
        CheckConstraint(
            "payment_status IN ('paid', 'unpaid')",
            name="ck_expenses_payment_status",
        ),
    )


class ExpenseCorrection(Base, TimestampMixin):
    """Audit trail for correcting a posted ``Expense`` — one row per
    correction, snapshotting the *pre-correction* state of every field
    ``correct_expense`` (F6 Task 22) may change. Added ``exp_0006``, F6
    Task 21. Never mutated/deleted — same "insert a new audit row, never
    touch history" convention as every other reversal/correction table
    this program has built (``TreasuryEntry``, ``FundConsumption``,
    ``CardSettlement``'s own reversal columns).

    ``previous_posting_reference`` is a traceable reference ``expenses``
    legitimately knows (the key *it* generated and published for the
    original posting, e.g. ``f"expense:{expense_id}"`` — the same
    convention ``treasury.posting``'s own ``f"payment:{payment_id}"``
    idempotency keys use), **never** "the actual account the money posted
    to," which only ``treasury``'s own ledger knows and which this module
    structurally cannot store without creating a cross-module dependency
    (``expenses.manifest.depends`` stays ``[]`` except ``media``).
    Nullable: an ``Expense`` created ``payment_status='unpaid'`` never
    published ``EXPENSE_RECORDED`` (Task 22), so it has no posting
    reference to snapshot.
    """

    __tablename__ = "expense_corrections"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    expense_id: Mapped[UUID] = mapped_column(
        ForeignKey("expenses.id", ondelete="RESTRICT"), index=True
    )
    corrected_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"), index=True)
    corrected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str] = mapped_column(Text)
    previous_amount: Mapped[Decimal] = mapped_column(Numeric(13, 3))
    previous_expense_date: Mapped[date] = mapped_column(Date)
    previous_category: Mapped[str] = mapped_column(String(20))
    previous_currency: Mapped[str] = mapped_column(String(3))
    previous_method: Mapped[str] = mapped_column(String(20))
    previous_payment_status: Mapped[str] = mapped_column(String(10))
    previous_posting_reference: Mapped[str | None] = mapped_column(String(100), default=None)
    # Retry-safe correction (F6 Task 22): a repeated request with the same
    # key returns the original audit row rather than writing a second one.
    idempotency_key: Mapped[str] = mapped_column(String(100), unique=True)

    __table_args__ = (
        CheckConstraint("reason != ''", name="ck_expense_corrections_reason_not_empty"),
    )


class ExpenseReceipt(Base, TimestampMixin):
    """An uploaded receipt/invoice file for an ``Expense`` (F6 Task 24).

    Deliberately **not** the generic ``media.Document``/``MediaAttachment``
    polymorphic-attachment plumbing (``media.attachment_registry`` +
    ``AttachmentService``) that e.g. ``clinical_notes`` uses — that
    machinery is patient-centric (``Document.patient_id`` is a mandatory,
    non-nullable FK), and an expense receipt has no patient at all. This
    module instead reuses only ``media``'s lower-level, patient-agnostic
    seams — the pluggable storage backend (``media.storage
    .get_storage_backend``) and its own magic-byte-style content
    validation convention — via ``expenses.manifest.depends`` gaining
    ``media`` in this same task; the write side (``ExpenseReceiptService
    .upload``) is F6 Task 25.

    One row per uploaded file, append-only (no "replace the receipt"
    operation — upload a new one and remove the old one if needed, same
    "never silently rewrite financial history" convention as
    ``ExpenseCorrection``). ``storage_path`` is globally unique (same
    convention as ``media.Document.storage_path``) since it names a real
    location in the pluggable storage backend.
    """

    __tablename__ = "expense_receipts"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)
    expense_id: Mapped[UUID] = mapped_column(
        ForeignKey("expenses.id", ondelete="CASCADE"), index=True
    )
    original_filename: Mapped[str] = mapped_column(String(255))
    storage_path: Mapped[str] = mapped_column(String(500), unique=True)
    mime_type: Mapped[str] = mapped_column(String(100))
    file_size: Mapped[int] = mapped_column(Integer)
    uploaded_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))

    __table_args__ = (Index("idx_expense_receipts_clinic_expense", "clinic_id", "expense_id"),)
