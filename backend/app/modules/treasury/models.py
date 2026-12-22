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
    # cash | bank
    kind: Mapped[str] = mapped_column(String(8), default="cash")
    opening_balance: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=Decimal("0"))
    is_active: Mapped[bool] = mapped_column(default=True)

    __table_args__ = (
        UniqueConstraint("clinic_id", "name", name="uq_treasury_accounts_clinic_name"),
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
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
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

    __table_args__ = (
        CheckConstraint(
            "kind IN ('transfer_out', 'transfer_in', 'correction_in', 'correction_out', 'opening')",
            name="ck_treasury_entries_kind",
        ),
        CheckConstraint("amount > 0", name="ck_treasury_entries_amount_positive"),
        Index(
            "uq_treasury_entries_clinic_idempotency",
            "clinic_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
    )
