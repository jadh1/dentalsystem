"""Transactional payment workflows.

Service-level invariants:
- ``Σ allocation.amount == payment.base_currency_equivalent`` (CUR-04 —
  equal to ``payment.amount`` exactly when ``currency`` already is the
  organization's base currency, which is every payment before CUR-04
  and the overwhelming majority after it)
- ``Σ refund.amount ≤ payment.amount``
- Allocations to ``target_type='budget'`` must reference a budget in
  the same ``clinic_id``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import EventType, event_bus
from app.core.utils.currency import latest_exchange_rate, minor_unit, organization_currency_pair
from app.core.utils.dates import clinic_today_for
from app.modules.budget.models import Budget

from .exceptions import PaymentWorkflowError
from .models import Payment, PaymentAllocation, PaymentHistory, Refund
from .staged_collection import STAGED_COLLECTION_METHODS, StagedCollection


def _now() -> datetime:
    return datetime.now(UTC)


async def _validate_allocations_for_clinic(
    db: AsyncSession,
    clinic_id: UUID,
    allocations: list[dict],
    patient_id: UUID,
) -> None:
    """Confirm every budget target (and SET-01 reservation target) exists,
    belongs to ``clinic_id``, and — GitHub #185 — belongs to this same
    payment's own ``patient_id``. Without the patient check, a staff
    selection error or a stale form could credit one patient's invoice
    (or reserve an advance against an unrelated budget) using another
    patient's receipt within the same clinic: clinic scoping alone never
    ruled that out. Checked here, the one place both ``record_payment``
    and ``reallocate_payment`` funnel every budget/reservation target
    through, rather than in billing's downstream reconciliation — by the
    time an allocation exists to reconcile, the ownership mismatch has
    already happened."""
    budget_ids = {
        a["target_id"]
        for a in allocations
        if a["target_type"] == "budget" and a.get("target_id") is not None
    }
    reserved_budget_ids = {
        a.get("reserved_for_budget_id")
        for a in allocations
        if a.get("reserved_for_budget_id") is not None
    }
    for a in allocations:
        if a.get("reserved_for_budget_id") is not None and a["target_type"] != "on_account":
            raise PaymentWorkflowError(
                "reserved_for_budget_id is only valid when target_type='on_account'"
            )

    all_ids = budget_ids | reserved_budget_ids
    if not all_ids:
        return

    result = await db.execute(
        select(Budget.id, Budget.clinic_id, Budget.patient_id, Budget.status).where(
            Budget.id.in_(all_ids)
        )
    )
    rows = {row.id: row for row in result.all()}

    for bid in all_ids:
        row = rows.get(bid)
        if row is None:
            raise PaymentWorkflowError(f"Budget {bid} not found")
        if row.clinic_id != clinic_id:
            raise PaymentWorkflowError(f"Budget {bid} belongs to another clinic")
        if row.patient_id != patient_id:
            raise PaymentWorkflowError(f"Budget {bid} belongs to another patient")


def _allocations_sum(allocations: list[dict]) -> Decimal:
    return sum((Decimal(str(a["amount"])) for a in allocations), Decimal("0"))


async def _publish_allocated(
    db: AsyncSession,
    *,
    clinic_id: UUID,
    payment_id: UUID,
    patient_id: UUID,
    actor_id: UUID,
    allocation: PaymentAllocation,
    context: dict | None = None,
    previous_target_type: str | None = None,
    previous_target_id: UUID | None = None,
) -> None:
    # Published *transactionally* (ADR 0019): subscribers that declare a
    # ``db`` parameter (billing's budget↔invoice bridge) run inside this
    # session and their failure rolls the payment back.
    await event_bus.publish(
        EventType.PAYMENT_ALLOCATED,
        {
            "clinic_id": str(clinic_id),
            "payment_id": str(payment_id),
            "patient_id": str(patient_id),
            "actor_id": str(actor_id),
            "allocation_id": str(allocation.id),
            "target_type": allocation.target_type,
            "target_id": str(allocation.budget_id) if allocation.budget_id else None,
            "amount": str(allocation.amount),
            "previous_target_type": previous_target_type,
            "previous_target_id": str(previous_target_id) if previous_target_id else None,
            # Opaque caller context echoed verbatim; payments never reads it.
            "context": context or {},
            "occurred_at": _now().isoformat(),
        },
        db=db,
    )


async def _resolve_currency_conversion(
    db: AsyncSession,
    *,
    organization_id: UUID | None,
    currency: str,
    amount: Decimal,
) -> tuple[Decimal, Decimal | None]:
    """CUR-04: ``(base_currency_equivalent, fx_rate_applied)`` for one
    payment amount in ``currency``.

    ``organization_id=None`` (no organization resolvable for this clinic
    — a bare test fixture, or legacy data) preserves the pre-CUR-04
    behavior exactly: no conversion, ``base_currency_equivalent ==
    amount``. Otherwise ``currency`` must be the organization's base or
    secondary currency — ``update_clinic_metadata`` already enforces
    that a clinic's own effective currency can only ever be one of
    those two (§7/Part 1.2), so this never rejects anything the existing
    default call path could produce; it only matters for an explicit
    CUR-04 currency selection.
    """
    if organization_id is None:
        return amount, None

    base_currency, secondary_currency = await organization_currency_pair(db, organization_id)
    if currency == base_currency:
        return amount, None
    if secondary_currency is not None and currency == secondary_currency:
        rate_row = await latest_exchange_rate(db, organization_id)
        if rate_row is None:
            raise PaymentWorkflowError(
                f"No exchange rate configured to convert {currency} to {base_currency}"
            )
        # GitHub #10, DF-09 CUR-DB: hardcoded 2-decimal rounding here
        # silently truncated the third decimal for a 3-decimal base
        # currency (KWD/BHD/OMR) even after the DB column itself was
        # widened — the base currency's own minor unit is the correct
        # rounding step, not an assumption that every currency has
        # cents.
        equivalent = (amount / rate_row.rate).quantize(
            minor_unit(base_currency), rounding=ROUND_HALF_UP
        )
        return equivalent, rate_row.rate
    raise PaymentWorkflowError(
        f"{currency} is neither the organization's base ({base_currency}) nor "
        f"secondary ({secondary_currency}) currency"
    )


async def record_payment(
    db: AsyncSession,
    *,
    clinic_id: UUID,
    currency: str,
    patient_id: UUID,
    amount: Decimal,
    method: str,
    payment_date,
    recorded_by: UUID,
    allocations: list[dict],
    reference: str | None = None,
    notes: str | None = None,
    context: dict | None = None,
    idempotency_key: str | None = None,
    organization_id: UUID | None = None,
    base_currency_equivalent: Decimal | None = None,
    fx_rate_applied: Decimal | None = None,
    collection_batch_id: UUID | None = None,
    pending_collection_id: UUID | None = None,
) -> Payment:
    """Create a Payment with its allocations transactionally.

    ``idempotency_key`` (#365): when set and a payment with the same key
    already exists for the clinic, that payment is returned and nothing
    is written — a gateway callback / agent retry / public-API retry can
    never double-record money.

    Each item of ``allocations`` is ``{target_type, target_id?, amount,
    reserved_for_budget_id?}``. ``context`` is an opaque dict echoed into
    every ``payment.allocated`` payload for transactional subscribers
    (e.g. billing passes the invoice the user is collecting on); payments
    never interprets it.

    CUR-04: ``base_currency_equivalent``/``fx_rate_applied`` are normally
    computed here (via ``organization_id``) — pass them explicitly only
    from ``record_mixed_currency_checkout``, which has already validated
    the *aggregate* across every portion of a batch (D7) and must not
    have this function re-derive or re-validate a single portion in
    isolation.

    ``pending_collection_id`` (F6 Task 16): this function is the one
    chokepoint a ``bank_transfer``/``direct_debit`` payment must pass
    through — unlike every other method, these two can never be
    recorded directly. The caller must first stage the collection via
    ``staged_collection.claim()`` (operator confirms "we've initiated
    this transfer, waiting for it to clear") and pass the resulting
    row's id back in here once the money is actually verified received.
    The named ``StagedCollection`` row is loaded and locked
    (``FOR UPDATE``) so two concurrent confirmation attempts on the same
    row serialize — the loser re-reads the now-``confirmed`` row and is
    rejected, never double-spent. On success the row flips to
    ``confirmed`` in this same transaction, before the rest of this
    function's own transactional event publishes — a later failure
    (e.g. a forced treasury-posting error) rolls the flip back along
    with the ``Payment`` row itself. For every other method, a stray
    ``pending_collection_id`` is rejected rather than silently ignored —
    passing one for a method that was never staged is almost certainly
    caller error (a copy-pasted request, or a UI bug threading the
    wrong id through), and this module's existing posture elsewhere
    (``_validate_allocations_for_clinic``'s ``reserved_for_budget_id``
    check, ``record_mixed_currency_checkout``'s payload-mismatch
    rejection) is to fail loud on nonsense input rather than guess at
    caller intent.
    """
    if idempotency_key:
        existing = (
            await db.execute(
                select(Payment).where(
                    Payment.clinic_id == clinic_id,
                    Payment.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return existing

    staged: StagedCollection | None = None
    if method in STAGED_COLLECTION_METHODS:
        if pending_collection_id is None:
            raise PaymentWorkflowError(
                f"method={method!r} requires a pending_collection_id — claim it via "
                "staged_collection.claim() before calling record_payment"
            )
        staged = (
            await db.execute(
                select(StagedCollection)
                .where(StagedCollection.id == pending_collection_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if staged is None:
            raise PaymentWorkflowError(f"StagedCollection {pending_collection_id} not found")
        if staged.clinic_id != clinic_id:
            raise PaymentWorkflowError(
                f"StagedCollection {pending_collection_id} belongs to another clinic"
            )
        if staged.patient_id != patient_id:
            raise PaymentWorkflowError(
                f"StagedCollection {pending_collection_id} belongs to another patient"
            )
        if staged.status != "pending":
            raise PaymentWorkflowError(
                f"StagedCollection {pending_collection_id} is not pending "
                f"(status={staged.status!r})"
            )
        if staged.amount != amount:
            raise PaymentWorkflowError(
                f"StagedCollection {pending_collection_id} amount {staged.amount} does not "
                f"match the requested amount {amount}"
            )
        if staged.currency != currency:
            raise PaymentWorkflowError(
                f"StagedCollection {pending_collection_id} currency {staged.currency} does not "
                f"match the requested currency {currency}"
            )
    elif pending_collection_id is not None:
        raise PaymentWorkflowError(
            f"pending_collection_id is only valid for method in {STAGED_COLLECTION_METHODS}, "
            f"got method={method!r}"
        )

    if not allocations:
        raise PaymentWorkflowError("At least one allocation required")

    if base_currency_equivalent is None:
        base_currency_equivalent, fx_rate_applied = await _resolve_currency_conversion(
            db, organization_id=organization_id, currency=currency, amount=amount
        )
        allocated_total = _allocations_sum(allocations)
        if allocated_total != base_currency_equivalent:
            raise PaymentWorkflowError(
                f"Allocations sum {allocated_total} does not match payment amount "
                f"{base_currency_equivalent}"
            )
    # else: the batch checkout caller already validated the aggregate — see docstring.

    await _validate_allocations_for_clinic(db, clinic_id, allocations, patient_id)

    payment = Payment(
        clinic_id=clinic_id,
        patient_id=patient_id,
        amount=amount,
        currency=currency,
        base_currency_equivalent=base_currency_equivalent,
        fx_rate_applied=fx_rate_applied,
        collection_batch_id=collection_batch_id,
        method=method,
        payment_date=payment_date,
        reference=reference,
        notes=notes,
        recorded_by=recorded_by,
        idempotency_key=idempotency_key or None,
    )
    if idempotency_key:
        # Two *concurrent* calls with the same key both miss the pre-check
        # above; the partial unique index arbitrates. Savepoint so the
        # loser's failed INSERT doesn't poison the caller's transaction,
        # then adopt the winner's row — same shape as telephony's ingest.
        try:
            async with db.begin_nested():
                db.add(payment)
                await db.flush()
        except IntegrityError:
            winner = (
                await db.execute(
                    select(Payment).where(
                        Payment.clinic_id == clinic_id,
                        Payment.idempotency_key == idempotency_key,
                    )
                )
            ).scalar_one()
            return winner
    else:
        db.add(payment)
        await db.flush()  # need payment.id for allocations

    if staged is not None:
        # F6 Task 16: flip the staged row to `confirmed` in this same
        # transaction, now that `payment.id` exists. This happens
        # *before* the transactional event publishes below — a later
        # failure in one of those (e.g. a forced treasury-posting
        # error) rolls this flip back along with the Payment row and
        # its allocations, leaving the staged row exactly as it was
        # (`pending`) rather than stranding it `confirmed` with no
        # matching, durable Payment.
        staged.status = "confirmed"
        staged.confirmed_payment_id = payment.id
        staged.confirmed_at = _now()

    created_allocations: list[PaymentAllocation] = []
    for spec in allocations:
        alloc = PaymentAllocation(
            id=uuid4(),
            clinic_id=clinic_id,
            payment_id=payment.id,
            target_type=spec["target_type"],
            budget_id=spec.get("target_id") if spec["target_type"] == "budget" else None,
            reserved_for_budget_id=spec.get("reserved_for_budget_id"),
            amount=Decimal(str(spec["amount"])),
            created_by=recorded_by,
        )
        db.add(alloc)
        created_allocations.append(alloc)

    db.add(
        PaymentHistory(
            clinic_id=clinic_id,
            payment_id=payment.id,
            action="created",
            changed_by=recorded_by,
            changed_at=_now(),
            previous_state=None,
            new_state={
                "amount": str(amount),
                "method": method,
                # GitHub #188: id + reserved_for_budget_id, same shape as
                # every other allocation snapshot in this module — a
                # reservation created here must be visible from its own
                # creation, not just from a later reassignment/release.
                "allocations": [
                    {
                        "id": str(alloc.id),
                        "target_type": alloc.target_type,
                        "target_id": str(alloc.budget_id) if alloc.budget_id else None,
                        "amount": str(alloc.amount),
                        "reserved_for_budget_id": str(alloc.reserved_for_budget_id)
                        if alloc.reserved_for_budget_id
                        else None,
                    }
                    for alloc in created_allocations
                ],
            },
        )
    )

    await db.flush()

    # Transactional publish (ADR 0019, F6 Task 14): treasury posts the
    # matching TreasuryEntry inside this same session, so a posting
    # failure aborts the whole payment rather than leaving money
    # recorded with no treasury leg. Offering db= here is additive and
    # backward-compatible — _wants_db inspects each handler's own
    # signature. notifications' own on_payment_recorded was
    # deliberately own-session at the time this comment was written;
    # that turned out to be the second instance of the B34-TX bug
    # class (registered before treasury, so a treasury posting
    # failure after this handler's own independent commit left a
    # durably-queued "payment received" notification for a payment
    # that got rolled back) and was converted to transactional
    # (begin_nested on this same session) on 2026-12-23 — see its own
    # docstring in notifications/handlers.py.
    await event_bus.publish(
        EventType.PAYMENT_RECORDED,
        {
            "clinic_id": str(clinic_id),
            "payment_id": str(payment.id),
            "patient_id": str(patient_id),
            "amount": str(amount),
            "currency": currency,
            "method": method,
            "payment_date": payment_date.isoformat(),
            "occurred_at": _now().isoformat(),
        },
        db=db,
    )
    for alloc in created_allocations:
        await _publish_allocated(
            db,
            clinic_id=clinic_id,
            payment_id=payment.id,
            patient_id=patient_id,
            actor_id=recorded_by,
            allocation=alloc,
            context=context,
        )

    return payment


async def reallocate_payment(
    db: AsyncSession,
    *,
    clinic_id: UUID,
    payment: Payment,
    new_allocations: list[dict],
    changed_by: UUID,
) -> Payment:
    """Replace a payment's allocations atomically.

    New allocations must sum to ``payment.base_currency_equivalent`` —
    the same invariant ``record_payment`` enforces (CUR-04; see this
    module's own docstring). ``payment.amount`` is the *nominal* figure
    in whatever currency the payment was collected in — for a payment
    in the organization's secondary currency, comparing against it
    directly rejects a perfectly valid same-value reallocation (DF-01,
    GitHub #2): a receptionist moving a 4,000,000 LBP (USD 40)
    allocation would need to re-enter 4,000,000 as the "amount", not
    USD 40, and a stale rate at reallocation time would silently shift
    the required total. Previous allocation rows are deleted; new rows
    are created. One ``payment.allocated`` event per new row carries
    the previous target so subscribers can reconcile budget/on_account/
    invoice balances.
    """
    if not new_allocations:
        raise PaymentWorkflowError("At least one allocation required")
    if _allocations_sum(new_allocations) != payment.base_currency_equivalent:
        raise PaymentWorkflowError("New allocations must sum to payment.base_currency_equivalent")

    await _validate_allocations_for_clinic(db, clinic_id, new_allocations, payment.patient_id)

    # GitHub #188: every history snapshot below carries allocation id,
    # amount, target and `reserved_for_budget_id` — the prior shape
    # omitted the reserved budget on both sides, so a reservation moved
    # from quote A to B (or unreserved outright) was indistinguishable
    # in the audit trail from a plain on_account->on_account move.
    previous_state = [
        {
            "id": str(a.id),
            "target_type": a.target_type,
            "target_id": str(a.budget_id) if a.budget_id else None,
            "amount": str(a.amount),
            "reserved_for_budget_id": str(a.reserved_for_budget_id)
            if a.reserved_for_budget_id
            else None,
        }
        for a in payment.allocations
    ]

    # ``delete-orphan`` on ``Payment.allocations`` issues the DELETEs;
    # keeping the collection authoritative avoids a double delete.
    payment.allocations.clear()
    await db.flush()

    created_allocations: list[PaymentAllocation] = []
    for spec in new_allocations:
        alloc = PaymentAllocation(
            id=uuid4(),
            clinic_id=clinic_id,
            payment_id=payment.id,
            target_type=spec["target_type"],
            budget_id=spec.get("target_id") if spec["target_type"] == "budget" else None,
            reserved_for_budget_id=spec.get("reserved_for_budget_id"),
            amount=Decimal(str(spec["amount"])),
            created_by=changed_by,
        )
        payment.allocations.append(alloc)
        created_allocations.append(alloc)

    db.add(
        PaymentHistory(
            clinic_id=clinic_id,
            payment_id=payment.id,
            action="reallocated",
            changed_by=changed_by,
            changed_at=_now(),
            previous_state={"allocations": previous_state},
            new_state={
                "allocations": [
                    {
                        "id": str(alloc.id),
                        "target_type": alloc.target_type,
                        "target_id": str(alloc.budget_id) if alloc.budget_id else None,
                        "amount": str(alloc.amount),
                        "reserved_for_budget_id": str(alloc.reserved_for_budget_id)
                        if alloc.reserved_for_budget_id
                        else None,
                    }
                    for alloc in created_allocations
                ]
            },
        )
    )

    await db.flush()

    for alloc in created_allocations:
        await _publish_allocated(
            db,
            clinic_id=clinic_id,
            payment_id=payment.id,
            patient_id=payment.patient_id,
            actor_id=changed_by,
            allocation=alloc,
        )

    return payment


async def refund_payment(
    db: AsyncSession,
    *,
    clinic_id: UUID,
    payment: Payment,
    amount: Decimal | None,
    method: str,
    reason_code: str,
    reason_note: str | None,
    refunded_by: UUID,
    amount_tolerance: Decimal = Decimal("0"),
    release_reservation: Decimal = Decimal("0"),
) -> Refund:
    """Create a Refund row, enforcing the per-payment cap.

    ``amount=None`` means "refund exactly whatever remains, net of any
    reservation" (GitHub #168): a caller that already knows it intends
    to drain this payment's entire remaining headroom — e.g.
    ``settlement.build_reversal_settlement_portions``'s automatic
    FIFO allocation, when a payment's base-currency-converted headroom
    is the binding constraint — must not instead pass a base-currency
    amount independently re-converted back to this payment's own
    currency via its frozen ``fx_rate_applied``. That round-trip
    (native → base, rounded to 2 decimals, → native again) is lossy:
    a 100,000 LBP headroom at 89,500 LBP/USD converts to 1.12 USD
    (rounds up from 1.1173...) and back to 100,240 LBP — 240 LBP
    *more* than the payment ever held, rejected by the cap check below;
    a 1,000,000 LBP headroom converts to 11.17 USD (rounds down) and
    back to 999,715 LBP — 285 LBP *less* than the patient is actually
    owed on a true final reversal, with no error raised at all to flag
    the shortfall. Resolving ``None`` to the exact remaining headroom
    here, under the same lock the cap check already takes, is exact by
    construction (no conversion involved) and can never itself violate
    the cap.

    GitHub #168 (manually-specified portions / pending execution — out
    of scope for the automatic-FIFO ``amount=None`` fix above, since
    only the FIFO allocator can reliably declare up front "this is a
    full drain"): ``amount_tolerance`` covers the identical round-trip
    error for every other caller. When the requested (already-
    converted) ``amount`` is within ``amount_tolerance`` of the
    payment's real remaining headroom, this snaps to that exact
    remaining amount instead of rejecting a legitimate full refund for
    being a few units "too high", or silently stranding a few native
    units when it was meant to drain the payment exactly. Zero (the
    default) preserves the exact cap for every ordinary refund.

    GitHub #182: the cap also reserves ``payment.reserved_amount`` —
    native-currency headroom another module (billing, for a ``pending``
    credit-note settlement portion) has already earmarked for a refund
    that hasn't executed yet. An ordinary direct refund (which never
    passes ``release_reservation``) therefore cannot consume headroom a
    pending commitment is counting on — including when it passes
    ``amount=None``, which resolves against headroom net of other
    reservations, never the payment's raw remaining balance.
    ``release_reservation`` lets the caller that is *executing* its own
    already-reserved portion release that exact amount from
    ``reserved_amount`` as part of this same locked call, so the
    portion being spent is never counted against itself (it would
    otherwise show up both in ``reserved_amount`` and, the instant this
    succeeds, in ``already_refunded``).
    """
    if amount is not None and amount <= 0:
        raise PaymentWorkflowError("Refund amount must be > 0")

    # Serialize concurrent refunds on the same payment (audit S3/C1, #97):
    # lock the payment row so the sum-and-cap check below can't race with
    # another refund and let Σrefund exceed payment.amount.
    await db.execute(select(Payment.id).where(Payment.id == payment.id).with_for_update())

    result = await db.execute(
        select(func.coalesce(func.sum(Refund.amount), Decimal("0"))).where(
            Refund.payment_id == payment.id
        )
    )
    already_refunded: Decimal = result.scalar_one()
    other_reserved = payment.reserved_amount - release_reservation
    remaining = payment.amount - already_refunded - other_reserved

    if amount is None:
        amount = remaining
    elif amount_tolerance > 0 and abs(amount - remaining) <= amount_tolerance:
        amount = remaining

    if amount <= 0:
        raise PaymentWorkflowError("Refund amount must be > 0")
    if already_refunded + other_reserved + amount > payment.amount:
        raise PaymentWorkflowError(
            f"Refund {amount} exceeds remaining cap {remaining} for payment {payment.id} "
            f"(already refunded {already_refunded}, reserved by other commitments "
            f"{other_reserved})"
        )
    if release_reservation > 0:
        payment.reserved_amount -= release_reservation

    now = _now()
    refund = Refund(
        clinic_id=clinic_id,
        payment_id=payment.id,
        amount=amount,
        method=method,
        reason_code=reason_code,
        reason_note=reason_note,
        refunded_at=now,
        refunded_by=refunded_by,
    )
    db.add(refund)

    db.add(
        PaymentHistory(
            clinic_id=clinic_id,
            payment_id=payment.id,
            action="refunded",
            changed_by=refunded_by,
            changed_at=now,
            previous_state={"refunded_total": str(already_refunded)},
            new_state={
                "refunded_total": str(already_refunded + amount),
                "refund_amount": str(amount),
                "reason_code": reason_code,
            },
        )
    )

    await db.flush()

    # Transactional publish (ADR 0019): billing recomputes the status of
    # invoices this payment was imputed to, inside this same session.
    await event_bus.publish(
        EventType.PAYMENT_REFUNDED,
        {
            "clinic_id": str(clinic_id),
            "payment_id": str(payment.id),
            "refund_id": str(refund.id),
            "amount": str(amount),
            "currency": payment.currency,
            "reason_code": reason_code,
            "refunded_by": str(refunded_by),
            "occurred_at": now.isoformat(),
        },
        db=db,
    )

    return refund


async def reserve_payment_amount(
    db: AsyncSession,
    *,
    clinic_id: UUID,
    payment: Payment,
    amount: Decimal,
) -> None:
    """GitHub #182: earmark ``amount`` of this payment's native balance
    for a refund that will execute later (a ``pending`` credit-note
    settlement portion), under the same cap ``refund_payment`` enforces
    — Σ already-refunded + Σ already-reserved + this reservation must
    not exceed ``payment.amount``. Locks the payment row first, same as
    ``refund_payment``, so concurrent reservations can't both pass.

    ``clinic_id`` is redundant with the caller's own clinic-scoped load
    of ``payment`` (same defense-in-depth shape as ``refund_payment``'s
    identical self-lock) — explicit here rather than trusting the
    caller alone, and required by this codebase's tenant-isolation
    structural guard (``test_tenant_scope_convention.py``).
    """
    if amount <= 0:
        raise PaymentWorkflowError("Reservation amount must be > 0")

    await db.execute(
        select(Payment.id)
        .where(Payment.id == payment.id, Payment.clinic_id == clinic_id)
        .with_for_update()
    )

    result = await db.execute(
        select(func.coalesce(func.sum(Refund.amount), Decimal("0"))).where(
            Refund.payment_id == payment.id
        )
    )
    already_refunded: Decimal = result.scalar_one()
    if already_refunded + payment.reserved_amount + amount > payment.amount:
        raise PaymentWorkflowError(
            f"Reservation of {amount} exceeds remaining cap "
            f"{payment.amount - already_refunded - payment.reserved_amount} "
            f"for payment {payment.id}"
        )
    payment.reserved_amount += amount


async def release_reserved_advances_for_budget(
    db: AsyncSession,
    *,
    clinic_id: UUID,
    budget_id: UUID,
    actor_id: UUID,
) -> list[PaymentAllocation]:
    """SET-01 (financial architecture program F4): convert every on-account
    allocation reserved for ``budget_id`` into a real ``target_type='budget'``
    allocation.

    This is the one place a reservation's "applies only when its named
    target is actually billed" rule is enforced. Called by billing
    (``payment_bridge``, which already depends on this module per ADR
    0010) immediately before its existing ``sweep_budget_into_invoice`` —
    converting the row here is what makes that already-proven FIFO sweep
    pick it up; this function does no invoice-facing work itself. The
    caller is expected to already hold a lock on ``budget_id`` (billing's
    own ``lock_budget``) for the duration, so no additional lock is taken
    here beyond the row-level ``FOR UPDATE`` on the allocations themselves.
    """
    result = await db.execute(
        select(PaymentAllocation)
        .where(
            PaymentAllocation.clinic_id == clinic_id,
            PaymentAllocation.target_type == "on_account",
            PaymentAllocation.reserved_for_budget_id == budget_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    allocations = list(result.scalars().all())
    now = _now()
    for alloc in allocations:
        # GitHub #188: id + amount, so the audit trail can identify
        # exactly which allocation (and how much) moved — the prior
        # shape recorded only the target change, indistinguishable from
        # any other allocation on the same budget.
        previous_state = {
            "id": str(alloc.id),
            "target_type": alloc.target_type,
            "target_id": None,
            "amount": str(alloc.amount),
            "reserved_for_budget_id": str(budget_id),
        }
        alloc.target_type = "budget"
        alloc.budget_id = budget_id
        alloc.reserved_for_budget_id = None
        db.add(
            PaymentHistory(
                clinic_id=clinic_id,
                payment_id=alloc.payment_id,
                action="reserved_advance_released",
                changed_by=actor_id,
                changed_at=now,
                previous_state=previous_state,
                new_state={
                    "id": str(alloc.id),
                    "target_type": "budget",
                    "target_id": str(budget_id),
                    "amount": str(alloc.amount),
                },
            )
        )
    if allocations:
        await db.flush()
    return allocations


async def release_reservation_on_terminal_budget(
    db: AsyncSession,
    *,
    clinic_id: UUID,
    budget_id: UUID,
    actor_id: UUID,
) -> list[PaymentAllocation]:
    """GitHub #187: release any on-account reservation still pointed at a
    budget that just became terminal *without* being billed (rejected,
    cancelled, or expired). Unlike ``release_reserved_advances_for_budget``
    (triggered by the budget's own first invoice issue), there is no
    invoice to apply the money to here — the reservation is simply
    cleared, returning the money to the patient's own unrestricted
    on-account balance with full audit history. Idempotent: a budget with
    no reservation (the common case) touches no row. ``PaymentHistory.
    changed_by`` is NOT NULL, so the automatic expiry sweep (no human
    actor) passes the budget's own ``created_by`` — same fallback
    ``BudgetWorkflowService.check_expired_budgets`` already uses for its
    own history entry.
    """
    result = await db.execute(
        select(PaymentAllocation)
        .where(
            PaymentAllocation.clinic_id == clinic_id,
            PaymentAllocation.target_type == "on_account",
            PaymentAllocation.reserved_for_budget_id == budget_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    allocations = list(result.scalars().all())
    now = _now()
    for alloc in allocations:
        # GitHub #188: id + amount alongside the budget, matching the
        # other release path's audit shape.
        previous_state = {
            "id": str(alloc.id),
            "target_type": alloc.target_type,
            "amount": str(alloc.amount),
            "reserved_for_budget_id": str(budget_id),
        }
        alloc.reserved_for_budget_id = None
        db.add(
            PaymentHistory(
                clinic_id=clinic_id,
                payment_id=alloc.payment_id,
                action="reserved_advance_terminal",
                changed_by=actor_id,
                changed_at=now,
                previous_state=previous_state,
                new_state={
                    "id": str(alloc.id),
                    "target_type": "on_account",
                    "amount": str(alloc.amount),
                    "reserved_for_budget_id": None,
                },
            )
        )
    if allocations:
        await db.flush()
    return allocations


async def record_mixed_currency_checkout(
    db: AsyncSession,
    *,
    clinic_id: UUID,
    organization_id: UUID | None,
    patient_id: UUID,
    recorded_by: UUID,
    portions: list[dict],
    reference: str | None = None,
    notes: str | None = None,
    context: dict | None = None,
    idempotency_key: str | None = None,
) -> list[Payment]:
    """§11 (financial architecture program F4): one Collect Payment action
    spanning more than one currency/method portion — e.g. $50 USD cash +
    4,000,000 LBP cash for one $90 charge.

    Each ``portions`` item is ``{amount, currency, method, allocations,
    reference?, notes?}`` — same allocation shape as ``record_payment``.
    Creates one ``Payment`` row per portion, all sharing one freshly
    generated ``collection_batch_id``, in this one transaction.

    D7's rounding tolerance applies to the *aggregate* across every
    portion, not to each portion individually (canonical doc §11): a
    portion's own allocations must still sum exactly to that portion's
    own ``base_currency_equivalent` (no per-portion slack — same
    exactness ``record_payment`` already enforces for an ordinary single
    payment), but the checkout as a whole is accepted if the total
    declared across every portion's allocations is within one minor unit
    of the organization's base currency of the total base-currency
    equivalent actually collected — a portion can be currency-exact on
    its own while the sum still carries a small aggregate remainder from
    an exchange rate that doesn't divide evenly.

    ``idempotency_key`` (GitHub #171): the per-payment key (#365) only
    covers a single ``record_payment`` call — this endpoint previously had
    no batch-level equivalent, so a lost-response retry of a whole checkout
    (e.g. $50 cash + 4,000,000 LBP cash) could record the entire batch
    twice. When set, each portion gets a deterministic derived key
    (``f"{idempotency_key}:{i}"``) so the existing per-payment idempotency
    machinery in ``record_payment`` (including its concurrent-retry
    savepoint arbitration) does the actual dedup work — this function only
    adds the batch-level replay/fingerprint check below. A full match on
    every derived key short-circuits the whole function and returns the
    original payments, in order, without writing anything; the retry must
    describe the identical patient/portions or it's rejected as a changed
    payload rather than silently returned.
    """
    if not portions:
        raise PaymentWorkflowError("At least one portion required")

    derived_keys: list[str] | None = None
    if idempotency_key:
        derived_keys = [f"{idempotency_key}:{i}" for i in range(len(portions))]
        existing_by_key = {
            p.idempotency_key: p
            for p in (
                await db.execute(
                    select(Payment).where(
                        Payment.clinic_id == clinic_id,
                        Payment.idempotency_key.in_(derived_keys),
                    )
                )
            )
            .scalars()
            .all()
        }
        if existing_by_key:
            if len(existing_by_key) != len(portions):
                # A prior checkout under this key covered a different
                # number of portions, or a concurrent request is still
                # mid-flight in another transaction. Either way this is
                # not a clean replay — never guess which rows to return.
                raise PaymentWorkflowError(
                    "idempotency_key already used for a different checkout payload"
                )
            replay: list[Payment] = []
            for i, portion in enumerate(portions):
                existing = existing_by_key[derived_keys[i]]
                if (
                    existing.patient_id != patient_id
                    or existing.currency != portion["currency"]
                    or existing.method != portion["method"]
                    or Decimal(str(existing.amount)) != Decimal(str(portion["amount"]))
                ):
                    raise PaymentWorkflowError(
                        "idempotency_key already used for a different checkout payload"
                    )
                replay.append(existing)
            return replay

    base_currency = (
        (await organization_currency_pair(db, organization_id))[0]
        if organization_id is not None
        else portions[0]["currency"]
    )
    tolerance = minor_unit(base_currency)

    resolved: list[tuple[dict, Decimal, Decimal | None]] = []
    total_base_equivalent = Decimal("0")
    total_allocated = Decimal("0")
    for portion in portions:
        currency = portion["currency"]
        amount = Decimal(str(portion["amount"]))
        allocations = portion["allocations"]
        if not allocations:
            raise PaymentWorkflowError("At least one allocation required per portion")
        base_equivalent, fx_rate_applied = await _resolve_currency_conversion(
            db, organization_id=organization_id, currency=currency, amount=amount
        )
        # DF-02 (GitHub #3): per-portion attribution, alongside the
        # aggregate check below — this was previously unenforced here,
        # since `record_payment` itself skips its own equality check
        # whenever a pre-resolved `base_currency_equivalent` is passed
        # in (see its own docstring). Without a per-portion bound, an
        # arbitrarily large excess on one portion could silently cancel
        # an equally large shortfall on another and still pass the
        # aggregate tolerance — attributing the wrong amount to each
        # individual payment while the checkout as a whole looked
        # correct. Bounded by the same D7 minor-unit tolerance (not
        # exact equality) so a single portion's own legitimate
        # rounding remainder is still accepted.
        portion_allocated = _allocations_sum(allocations)
        if abs(portion_allocated - base_equivalent) > tolerance:
            raise PaymentWorkflowError(
                f"Portion allocations sum to {portion_allocated}, more than {tolerance} "
                f"away from this portion's base-currency equivalent {base_equivalent}"
            )
        resolved.append((portion, base_equivalent, fx_rate_applied))
        total_base_equivalent += base_equivalent
        total_allocated += portion_allocated

    if abs(total_allocated - total_base_equivalent) > tolerance:
        raise PaymentWorkflowError(
            f"Allocations across the checkout sum to {total_allocated}, more than "
            f"{tolerance} away from the total base-currency equivalent "
            f"{total_base_equivalent}"
        )

    batch_id = uuid4()
    created: list[Payment] = []
    for i, (portion, base_equivalent, fx_rate_applied) in enumerate(resolved):
        payment = await record_payment(
            db,
            clinic_id=clinic_id,
            currency=portion["currency"],
            patient_id=patient_id,
            amount=Decimal(str(portion["amount"])),
            method=portion["method"],
            payment_date=portion.get("payment_date") or await clinic_today_for(db, clinic_id),
            recorded_by=recorded_by,
            allocations=portion["allocations"],
            reference=portion.get("reference", reference),
            notes=portion.get("notes", notes),
            context=context,
            base_currency_equivalent=base_equivalent,
            fx_rate_applied=fx_rate_applied,
            collection_batch_id=batch_id,
            idempotency_key=derived_keys[i] if derived_keys else None,
        )
        created.append(payment)
    return created


__all__ = [
    "PaymentWorkflowError",
    "record_payment",
    "record_mixed_currency_checkout",
    "reallocate_payment",
    "refund_payment",
    "release_reserved_advances_for_budget",
]
