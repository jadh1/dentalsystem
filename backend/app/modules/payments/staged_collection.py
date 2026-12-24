"""Staged (pending) bank_transfer / direct_debit collections (F6 Task 16).

``bank_transfer``/``direct_debit`` can't be recorded as a confirmed
``Payment`` the instant staff enters them — unlike cash/card, the money
isn't actually in hand yet, only initiated. This module gives those two
methods a real two-step lifecycle:

1. ``claim()`` — staff confirms "we've initiated this transfer, we're
   waiting for it to clear" and a ``StagedCollection`` row is inserted
   with ``status='pending'``.
2. Once the money is verified received (a bank statement, a
   reconciliation step — always a human action; this module does not
   listen for any bank webhook), ``workflow.record_payment`` is called
   with ``pending_collection_id`` set to this row's id. That function
   is the one chokepoint that validates the staged row and, on success,
   flips it to ``status='confirmed'`` in the same transaction as the
   real ``Payment`` insert — see its own docstring.
3. ``cancel()`` — staff can abandon a still-``pending`` claim (the
   transfer never arrived, or was entered by mistake) without ever
   creating a ``Payment``.

Deliberately NOT built here (see the task's own "What NOT to do"):
no automated webhook-driven confirmation, and no wiring into
``REFUND_REASON_CODES``'s ``"payment_returned"`` code — that's for a
later, separate automated direct-debit-bounce task.

Raises ``PaymentWorkflowError`` (imported from ``.exceptions``, the
same type ``workflow.record_payment`` raises) so a router catching one
exception type covers both the staging and the confirmation chokepoint
— deliberately not a different exception type, since callers (the
router, the agent tool layer) have no reason to distinguish "a staged
collection is malformed" from "a payment precondition failed"; both
are a clean 422.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    func,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, joinedload, mapped_column, relationship

from app.database import Base, TimestampMixin

from .exceptions import PaymentWorkflowError

if TYPE_CHECKING:
    from app.core.auth.models import Clinic, User
    from app.modules.patients.models import Patient

# The only two methods a StagedCollection may stage — kept narrow and
# explicit (not "every method but cash/card") so a future new payment
# method defaults to "recorded directly," the safer default, rather than
# silently requiring staging just because nobody updated this set.
STAGED_COLLECTION_METHODS: frozenset[str] = frozenset({"bank_transfer", "direct_debit"})

_STATUSES = ("pending", "confirmed", "cancelled")


def _now() -> datetime:
    # Deliberately NOT imported from workflow.py — that would recreate
    # the exact import cycle this module exists to avoid (workflow.py
    # imports STAGED_COLLECTION_METHODS/StagedCollection from here).
    return datetime.now(UTC)


def _json_safe_allocations(allocations: list[dict]) -> list[dict]:
    """``StagedCollection.allocations`` is a plain JSONB column — the
    stdlib ``json`` module asyncpg's JSONB adapter uses underneath
    can't serialize ``Decimal``/``UUID`` directly, unlike the real
    ``PaymentAllocation`` row ``record_payment`` eventually creates
    (ordinary typed columns). Callers pass the same ``AllocationCreate``-
    shaped dicts ``record_payment`` itself accepts (``amount`` as
    ``Decimal``, ``target_id``/``reserved_for_budget_id`` as ``UUID``);
    this stores the same values as plain strings, purely for JSONB
    storage — it does not change what record_payment later receives
    when the collection is confirmed (the confirming caller passes its
    own fresh ``allocations``, validated independently)."""
    safe: list[dict] = []
    for item in allocations:
        copy = dict(item)
        amount = copy.get("amount")
        if isinstance(amount, Decimal):
            copy["amount"] = str(amount)
        for key in ("target_id", "reserved_for_budget_id"):
            value = copy.get(key)
            if isinstance(value, UUID):
                copy[key] = str(value)
        safe.append(copy)
    return safe


class StagedCollection(Base, TimestampMixin):
    """A bank_transfer/direct_debit collection awaiting confirmation.

    Model + service functions share this one file — matching this
    module's existing precedent of keeping a feature's model and its
    transactional functions together rather than a separate
    models.py/workflow.py split for every feature (``events.py``
    mixes handler functions with no models at all; the bulk of actual
    models live in ``models.py`` only because they predate this
    convention question — the Payment/PaymentAllocation/Refund/
    PatientEarnedEntry/PaymentHistory split there is a pre-existing
    "ordinary SQLAlchemy models with no raison d'être to split"
    assemblage, not evidence that every model must live there).

    ``allocations`` mirrors exactly the ``{target_type, target_id?,
    amount, reserved_for_budget_id?}`` shape ``record_payment``'s own
    ``allocations`` parameter takes — validated again (against the
    *confirming* ``amount``/``currency``/clinic/patient) only once, at
    confirmation time inside ``record_payment`` itself; ``claim()``
    does not re-validate budget ownership here since the allocations
    aren't applied to anything yet — they're inert JSON until
    confirmation.
    """

    __tablename__ = "staged_collections"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)
    patient_id: Mapped[UUID] = mapped_column(ForeignKey("patients.id"), index=True)

    method: Mapped[str] = mapped_column(String(30))
    # Numeric(13, 3) — matches Payment.amount's own precision (pay_0012):
    # a staged collection must be able to represent exactly whatever
    # amount the eventual Payment will carry (KWD/BHD/OMR's 3 decimals
    # included), or the equality check in record_payment could reject a
    # legitimate confirmation on a rounding technicality.
    amount: Mapped[Decimal] = mapped_column(Numeric(13, 3))
    currency: Mapped[str] = mapped_column(String(3))

    # Same shape as record_payment's own `allocations` parameter —
    # [{target_type, target_id?, amount, reserved_for_budget_id?}, ...].
    allocations: Mapped[list[dict]] = mapped_column(JSONB)

    status: Mapped[str] = mapped_column(String(20), default="pending")

    claimed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    claimed_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))

    confirmed_payment_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("payments.id", ondelete="RESTRICT"), default=None
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)

    # Not in the task spec's own column list — added anyway, same audit
    # convention as claimed_at/claimed_by and confirmed_at/
    # confirmed_payment_id: every status transition this row can make
    # (pending -> confirmed, pending -> cancelled) has a "when" and a
    # "who" column. Omitting these two for cancellation only would make
    # it the one transition in this row's whole lifecycle with no audit
    # trail, for no savings (two nullable columns).
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    cancelled_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"), default=None)

    # Caller-supplied dedupe key — same convention as Payment.idempotency_key
    # (#365): unique per clinic when not null.
    idempotency_key: Mapped[str | None] = mapped_column(String(100), default=None)

    clinic: Mapped[Clinic] = relationship(foreign_keys=[clinic_id])
    patient: Mapped[Patient] = relationship()
    claimer: Mapped[User] = relationship(foreign_keys=[claimed_by])
    canceller: Mapped[User | None] = relationship(foreign_keys=[cancelled_by])

    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_staged_collections_amount_positive"),
        CheckConstraint(
            f"method IN {tuple(sorted(STAGED_COLLECTION_METHODS))}",
            name="ck_staged_collections_method",
        ),
        CheckConstraint(
            f"status IN {_STATUSES}",
            name="ck_staged_collections_status",
        ),
        Index("idx_staged_collections_clinic_patient", "clinic_id", "patient_id"),
        Index("idx_staged_collections_clinic_status", "clinic_id", "status"),
        Index(
            "uq_staged_collections_clinic_idempotency",
            "clinic_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
    )


async def claim(
    db: AsyncSession,
    *,
    clinic_id: UUID,
    patient_id: UUID,
    method: str,
    amount: Decimal,
    currency: str,
    allocations: list[dict],
    claimed_by: UUID,
    idempotency_key: str | None = None,
) -> StagedCollection:
    """Insert a ``pending`` ``StagedCollection`` row.

    ``idempotency_key`` (stricter than ``record_payment``'s own
    precedent, deliberately): a replay under the same key is only ever
    returned when ``patient_id``/``method``/``amount``/``currency`` all
    match the original claim exactly — a mismatch raises instead of
    silently handing back the wrong row. ``record_payment``'s own
    idempotency check returns the existing payment on any key match,
    with no content check at all (documented in that function's
    docstring and this module's CLAUDE.md) — acceptable there because a
    `Payment` is a single, already-fully-specified terminal fact; a
    mismatched replay for a *staged* collection is far more likely to
    be a genuine caller bug (a different amount/currency staged under a
    reused key) about to be *confirmed* against the wrong staged row,
    which is a materially worse failure mode than returning a slightly
    stale terminal payment. Confirming against the wrong row would
    silently misattribute money to the wrong allocations.
    """
    if method not in STAGED_COLLECTION_METHODS:
        raise PaymentWorkflowError(
            f"method={method!r} is not a staged-collection method "
            f"(must be one of {sorted(STAGED_COLLECTION_METHODS)})"
        )
    if not allocations:
        raise PaymentWorkflowError("At least one allocation required")

    if idempotency_key:
        existing = (
            await db.execute(
                select(StagedCollection).where(
                    StagedCollection.clinic_id == clinic_id,
                    StagedCollection.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            if (
                existing.patient_id != patient_id
                or existing.method != method
                or Decimal(str(existing.amount)) != Decimal(str(amount))
                or existing.currency != currency
            ):
                raise PaymentWorkflowError(
                    "idempotency_key already used for a different staged collection"
                )
            return existing

    staged = StagedCollection(
        clinic_id=clinic_id,
        patient_id=patient_id,
        method=method,
        amount=amount,
        currency=currency,
        allocations=_json_safe_allocations(allocations),
        status="pending",
        claimed_at=_now(),
        claimed_by=claimed_by,
        idempotency_key=idempotency_key or None,
    )

    if idempotency_key:
        # Two *concurrent* claims with the same key both miss the
        # pre-check above; the partial unique index arbitrates. Same
        # begin_nested()+IntegrityError-recovery shape as Payment's own
        # insert (workflow.record_payment) — savepoint so the loser's
        # failed INSERT doesn't poison the caller's transaction, then
        # adopt the winner's row.
        try:
            async with db.begin_nested():
                db.add(staged)
                await db.flush()
        except IntegrityError:
            winner = (
                await db.execute(
                    select(StagedCollection).where(
                        StagedCollection.clinic_id == clinic_id,
                        StagedCollection.idempotency_key == idempotency_key,
                    )
                )
            ).scalar_one()
            return winner
    else:
        db.add(staged)
        await db.flush()

    return staged


async def cancel(
    db: AsyncSession,
    *,
    clinic_id: UUID,
    staged_id: UUID,
    cancelled_by: UUID,
) -> StagedCollection:
    """Abandon a still-``pending`` staged collection.

    Loads+locks the row ``FOR UPDATE`` — the same lock
    ``record_payment`` takes to confirm — so a cancel and a concurrent
    confirmation attempt on the same row serialize; whichever loses the
    race re-reads the now-terminal status and is rejected cleanly
    rather than double-acting on the row.
    """
    staged = (
        await db.execute(
            select(StagedCollection)
            .where(StagedCollection.id == staged_id, StagedCollection.clinic_id == clinic_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if staged is None:
        raise PaymentWorkflowError(f"StagedCollection {staged_id} not found")
    if staged.status != "pending":
        raise PaymentWorkflowError(
            f"StagedCollection {staged_id} cannot be cancelled (status={staged.status!r})"
        )

    staged.status = "cancelled"
    staged.cancelled_by = cancelled_by
    staged.cancelled_at = _now()
    await db.flush()
    return staged


async def list_staged_collections(
    db: AsyncSession,
    clinic_id: UUID,
    *,
    status_filter: str | None = None,
    method: str | None = None,
    patient_id: UUID | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[StagedCollection], int]:
    """F6 Task 32. Clinic-scoped, paginated — same shape as
    ``PaymentService.list`` (``payments/service.py``). Defaults to every
    status (not just ``pending``) so the screen can also show a
    recently confirmed/cancelled row for context; the UI itself
    defaults its own status filter to ``pending`` since that's the
    actionable state.
    """
    filters = [StagedCollection.clinic_id == clinic_id]
    if status_filter:
        filters.append(StagedCollection.status == status_filter)
    if method:
        filters.append(StagedCollection.method == method)
    if patient_id:
        filters.append(StagedCollection.patient_id == patient_id)

    total_result = await db.execute(select(func.count(StagedCollection.id)).where(*filters))
    total = total_result.scalar() or 0

    offset = (page - 1) * page_size
    query = (
        select(StagedCollection)
        .where(*filters)
        .options(joinedload(StagedCollection.patient))
        .order_by(StagedCollection.claimed_at.desc(), StagedCollection.id)
        .offset(offset)
        .limit(page_size)
    )
    result = await db.execute(query)
    items = list(result.scalars().unique().all())
    return items, total


__all__ = [
    "STAGED_COLLECTION_METHODS",
    "StagedCollection",
    "cancel",
    "claim",
    "list_staged_collections",
]
