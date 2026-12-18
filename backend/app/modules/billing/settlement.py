"""Credit-note settlement (FIN-06, financial architecture program F5, §5).

A credit note settles via one or more typed portions — see
``models.CreditNoteSettlementPortion``'s own docstring for the five
types and what each one means. This module enforces the two caps and
drives each type's immediate consequence; the model only stores the
already-validated result.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.payments.models import Payment
from app.modules.payments.models import Refund as RefundModel
from app.modules.payments.workflow import PaymentWorkflowError, refund_payment

from .models import CreditNoteSettlementPortion, Invoice, InvoicePayment
from .service import compute_paid_summary

ZERO = Decimal("0.00")
_REFUND_LIKE_TYPES = ("refund", "pending")


class CreditNoteSettlementError(ValueError):
    """Raised when a settlement precondition fails (400/422)."""


async def _load_payment(db: AsyncSession, clinic_id: UUID, payment_id: UUID) -> Payment:
    payment = (
        await db.execute(
            select(Payment).where(Payment.id == payment_id, Payment.clinic_id == clinic_id)
        )
    ).scalar_one_or_none()
    if payment is None:
        raise CreditNoteSettlementError(f"Payment {payment_id} not found")
    return payment


async def create_settlement(
    db: AsyncSession,
    *,
    clinic_id: UUID,
    credit_note: Invoice,
    portions: list[dict],
    created_by: UUID,
) -> list[CreditNoteSettlementPortion]:
    """Settle a just-issued credit note via one or more typed portions.

    Each item of ``portions`` is ``{settlement_type, amount, payment_id?,
    method?}`` — ``payment_id`` required for ``refund``/``pending``;
    ``method`` (how the refund is disbursed) required for ``refund``.
    Settle-once: rejects if this credit note already has any portions.
    """
    if credit_note.credit_note_for_id is None:
        raise CreditNoteSettlementError(f"Invoice {credit_note.id} is not a credit note")
    if credit_note.status != "issued":
        raise CreditNoteSettlementError(
            f"Credit note must be issued before settlement (status={credit_note.status!r})"
        )
    if not portions:
        raise CreditNoteSettlementError("At least one settlement portion required")

    already_settled = await db.scalar(
        select(func.count())
        .select_from(CreditNoteSettlementPortion)
        .where(CreditNoteSettlementPortion.credit_note_id == credit_note.id)
    )
    if already_settled:
        raise CreditNoteSettlementError(f"Credit note {credit_note.id} is already settled")

    portions_total = sum((Decimal(str(p["amount"])) for p in portions), ZERO)
    credit_note_value = -credit_note.total  # credit note totals are stored negative
    if portions_total != credit_note_value:
        raise CreditNoteSettlementError(
            f"Settlement portions sum to {portions_total}, not the credit note's own "
            f"value {credit_note_value}"
        )

    # Lock the original invoice for the duration — serializes concurrent
    # settlements against the same original invoice's refund cap below.
    original_invoice = (
        await db.execute(
            select(Invoice)
            .where(Invoice.id == credit_note.credit_note_for_id, Invoice.clinic_id == clinic_id)
            .with_for_update()
        )
    ).scalar_one()

    # §5 cap 2: Σ refund/pending portions across every credit note of this
    # original invoice ≤ Σ actually collected on it.
    total_collected, _ = await compute_paid_summary(db, clinic_id, original_invoice.id)
    already_refund_committed = await db.scalar(
        select(func.coalesce(func.sum(CreditNoteSettlementPortion.amount), ZERO))
        .join(Invoice, Invoice.id == CreditNoteSettlementPortion.credit_note_id)
        .where(
            Invoice.credit_note_for_id == original_invoice.id,
            CreditNoteSettlementPortion.settlement_type.in_(_REFUND_LIKE_TYPES),
        )
    )
    new_refund_total = sum(
        (Decimal(str(p["amount"])) for p in portions if p["settlement_type"] in _REFUND_LIKE_TYPES),
        ZERO,
    )
    if already_refund_committed + new_refund_total > total_collected:
        raise CreditNoteSettlementError(
            f"Refund/pending portions of {new_refund_total} (plus {already_refund_committed} "
            f"already committed) would exceed {total_collected} actually collected on invoice "
            f"{original_invoice.id}"
        )

    now = datetime.now(UTC)
    created: list[CreditNoteSettlementPortion] = []
    for spec in portions:
        settlement_type = spec["settlement_type"]
        amount = Decimal(str(spec["amount"]))
        payment_id = spec.get("payment_id")
        if settlement_type in _REFUND_LIKE_TYPES and payment_id is None:
            raise CreditNoteSettlementError(
                f"payment_id is required for settlement_type={settlement_type!r}"
            )

        row = CreditNoteSettlementPortion(
            id=uuid4(),
            clinic_id=clinic_id,
            credit_note_id=credit_note.id,
            settlement_type=settlement_type,
            amount=amount,
            status="pending" if settlement_type == "pending" else "executed",
            payment_id=payment_id,
            created_by=created_by,
        )
        db.add(row)
        created.append(row)
        if settlement_type != "pending":
            row.executed_by = created_by
            row.executed_at = now

        if settlement_type == "refund":
            payment = await _load_payment(db, clinic_id, payment_id)
            try:
                refund = await refund_payment(
                    db,
                    clinic_id=clinic_id,
                    payment=payment,
                    amount=amount,
                    method=spec.get("method") or payment.method,
                    reason_code="credit_note",
                    reason_note=f"Credit note {credit_note.invoice_number or credit_note.id}",
                    refunded_by=created_by,
                )
            except PaymentWorkflowError as exc:
                raise CreditNoteSettlementError(str(exc)) from exc
            row.refund_id = refund.id
        # 'reduction' and 'credit' need no further action here — their
        # consequence is read live elsewhere (compute_paid_summary,
        # PatientReceivableService), not written at settlement time.
        # 'pending' and 'reapplication' are recorded only; see the model
        # docstring for what each is still missing.

    await db.flush()
    return created


async def execute_pending_settlement(
    db: AsyncSession,
    *,
    clinic_id: UUID,
    portion: CreditNoteSettlementPortion,
    method: str,
    executed_by: UUID,
) -> CreditNoteSettlementPortion:
    """Actually disburse a ``pending`` portion's intended refund now."""
    if portion.clinic_id != clinic_id:
        raise CreditNoteSettlementError(f"Settlement portion {portion.id} not found")
    if portion.settlement_type != "pending":
        raise CreditNoteSettlementError(f"Settlement portion {portion.id} is not of type 'pending'")
    if portion.status == "executed":
        raise CreditNoteSettlementError(f"Settlement portion {portion.id} already executed")

    assert portion.payment_id is not None  # enforced at creation
    payment = await _load_payment(db, clinic_id, portion.payment_id)
    try:
        refund = await refund_payment(
            db,
            clinic_id=clinic_id,
            payment=payment,
            amount=portion.amount,
            method=method,
            reason_code="credit_note",
            reason_note=f"Credit note settlement {portion.id} (pending refund executed)",
            refunded_by=executed_by,
        )
    except PaymentWorkflowError as exc:
        raise CreditNoteSettlementError(str(exc)) from exc

    portion.status = "executed"
    portion.refund_id = refund.id
    portion.executed_by = executed_by
    portion.executed_at = datetime.now(UTC)
    await db.flush()
    return portion


async def build_reversal_settlement_portions(
    db: AsyncSession,
    *,
    clinic_id: UUID,
    original_invoice: Invoice,
    credit_note_value: Decimal,
    settlement_preference: str,
) -> list[dict]:
    """FIN-13's remaining two cases (financial architecture program F5,
    §4): the automatic settlement for a credit note raised by a
    treatment reversal against an *issued* invoice line.

    Splits ``credit_note_value`` proportionally by how much of the
    whole original invoice has actually been paid (the same
    proportional-coverage idiom ``compute_paid_summary`` already uses
    for refund netting, applied here to reversal instead): the unpaid
    share becomes a ``reduction`` (nothing to refund — it was never
    collected); the paid share becomes either ``credit`` or ``refund``
    per ``settlement_preference`` (the one choice genuinely left to the
    authorized user triggering the reversal — §4's "chosen by the
    authorized user", scoped to this one decision rather than a
    per-line, per-portion picker, since a single reversal is one
    authorized correction).

    A ``refund`` preference FIFO-allocates across the original
    invoice's own linked payments, each capped at that specific
    payment's own remaining refundable amount (``refund_payment``'s own
    per-payment cap) — any leftover that genuinely can't be refunded
    (e.g. a payment already refunded elsewhere) falls back to ``credit``
    rather than silently being dropped.
    """
    if credit_note_value <= ZERO:
        return []

    total_paid, _ = await compute_paid_summary(db, clinic_id, original_invoice.id)
    paid_fraction = (
        min(total_paid / original_invoice.total, Decimal("1"))
        if original_invoice.total > ZERO
        else ZERO
    )
    paid_portion = (credit_note_value * paid_fraction).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    unpaid_portion = credit_note_value - paid_portion

    portions: list[dict] = []
    if unpaid_portion > ZERO:
        portions.append({"settlement_type": "reduction", "amount": unpaid_portion})
    if paid_portion <= ZERO:
        return portions

    if settlement_preference != "refund":
        portions.append({"settlement_type": "credit", "amount": paid_portion})
        return portions

    links = (
        await db.execute(
            select(InvoicePayment.payment_id, func.sum(InvoicePayment.amount))
            .where(
                InvoicePayment.clinic_id == clinic_id,
                InvoicePayment.invoice_id == original_invoice.id,
            )
            .group_by(InvoicePayment.payment_id)
            .order_by(func.min(InvoicePayment.created_at))
        )
    ).all()

    remaining = paid_portion
    for payment_id, imputed in links:
        if remaining <= ZERO:
            break
        payment_amount, already_refunded = (
            await db.execute(
                select(
                    Payment.amount,
                    func.coalesce(
                        select(func.sum(RefundModel.amount))
                        .where(RefundModel.payment_id == payment_id)
                        .scalar_subquery(),
                        ZERO,
                    ),
                ).where(Payment.id == payment_id)
            )
        ).one()
        refundable = min(imputed, payment_amount - already_refunded)
        take = min(remaining, refundable)
        if take > ZERO:
            portions.append({"settlement_type": "refund", "amount": take, "payment_id": payment_id})
            remaining -= take

    if remaining > ZERO:
        portions.append({"settlement_type": "credit", "amount": remaining})

    return portions
