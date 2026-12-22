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
from app.modules.payments.workflow import (
    PaymentWorkflowError,
    refund_payment,
    reserve_payment_amount,
)

from .models import CreditNoteSettlementPortion, Invoice, InvoicePayment
from .service import compute_paid_summary

ZERO = Decimal("0.00")
_REFUND_LIKE_TYPES = ("refund", "pending")


class CreditNoteSettlementError(ValueError):
    """Raised when a settlement precondition fails (400/422)."""


def _amount_in_payment_currency(amount: Decimal, payment: Payment) -> Decimal:
    """GitHub #76 (DF-75): a settlement portion's ``amount`` is expressed
    in the original invoice's own currency — ``refund_payment`` instead
    caps and records its own ``amount`` against ``Payment.amount``,
    which is in the payment's *own* currency (D3/§11: "a refund...
    carries its own authoritative amount/currency, fixed to that
    original payment's currency"). Passing the invoice-currency amount
    straight through silently mixed units whenever the payment's
    currency differs from the invoice's (e.g. a 40.00 USD credit
    refunded against a 4,000,000 LBP payment was recorded — and capped
    — as 40.00 LBP).

    Converts via the payment's own frozen ``fx_rate_applied``
    (secondary-currency units per one base-currency unit, set once at
    record time and never retroactively updated) — never today's
    exchange rate, so a later rate change never changes how much a
    historical payment refunds for. ``None`` means the payment's
    currency already *is* the base currency the invoice amount is
    expressed in, so no conversion applies.
    """
    if payment.fx_rate_applied is None:
        return amount
    return (amount * payment.fx_rate_applied).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _base_equivalent(
    amount_in_payment_currency: Decimal, fx_rate_applied: Decimal | None
) -> Decimal:
    """The inverse of ``_amount_in_payment_currency``: a payment-
    currency amount (e.g. ``Payment.amount``, ``Refund.amount`` after
    the #76 fix above) converted back to the base-currency units every
    other figure in this module (``InvoicePayment.amount``,
    ``credit_note_value``, a settlement portion's own ``amount``) is
    already expressed in. Needed by ``build_reversal_settlement_portions``,
    which compares a payment's native-currency remaining-refundable
    headroom against a base-currency ``imputed``/``remaining`` figure —
    the same unit mismatch #76 fixed at the ``refund_payment`` boundary,
    one step earlier in the same FIFO allocation.
    """
    if fx_rate_applied is None:
        return amount_in_payment_currency
    return (amount_in_payment_currency / fx_rate_applied).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )


def _native_rounding_tolerance(payment: Payment) -> Decimal:
    """GitHub #168: the maximum native-currency error the base↔native
    round-trip (``_base_equivalent`` then ``_amount_in_payment_currency``)
    can introduce — one base-currency "cent" (this module's own fixed
    2-decimal convention for every base-currency figure) converted at
    the payment's frozen rate. Zero for a payment already in the base
    currency (``fx_rate_applied is None``), where no conversion — and so
    no rounding error — exists at all.
    """
    if payment.fx_rate_applied is None:
        return Decimal("0")
    return Decimal("0.01") * payment.fx_rate_applied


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

    # DF-13 (GitHub #14): lock the credit note's own row *before* the
    # settle-once check below — without this, two concurrent requests
    # for the same credit note can both see zero existing portions and
    # both proceed, each inserting its own full set of portions (the
    # supporting index is non-unique, so nothing at the DB layer stops
    # this either). Locking first serializes them: the loser blocks
    # here until the winner commits, then its own count sees the
    # winner's rows and correctly rejects as already settled.
    await db.execute(select(Invoice.id).where(Invoice.id == credit_note.id).with_for_update())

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
            .execution_options(populate_existing=True)
        )
    ).scalar_one()

    # §5 cap 2: Σ refund/pending portions across every credit note of this
    # original invoice ≤ Σ actually collected on it.
    total_collected, current_balance_due = await compute_paid_summary(
        db, clinic_id, original_invoice.id
    )

    # GitHub #173: a ``reduction`` portion lowers the original invoice's
    # own open balance (never disburses cash — see
    # ``build_reversal_settlement_portions``'s module docstring) but was
    # never capped against that balance, only against the *credit note's
    # own* value (which in turn is capped against the original's gross
    # total by ``assert_within_creditable`` — a much looser bound that
    # ignores how much of the original was already paid). A 100 invoice
    # already paid 80 has only 20 of eligible unpaid headroom; a 50
    # reduction passed the gross-total cap and left 100 − 80 − 50 = −30
    # on the original with no refund or credit created for the excess.
    # ``current_balance_due`` already nets out every previously executed
    # reduction (``compute_paid_summary``'s own join), so a *new*
    # reduction must not exceed what's left of it.
    new_reduction_total = sum(
        (Decimal(str(p["amount"])) for p in portions if p["settlement_type"] == "reduction"),
        ZERO,
    )
    if new_reduction_total > current_balance_due:
        raise CreditNoteSettlementError(
            f"Reduction portions of {new_reduction_total} would exceed the "
            f"{current_balance_due} still unpaid on invoice {original_invoice.id}"
        )
    # GitHub #77 (DF-76): `total_collected` (compute_paid_summary) is
    # already refund-adjusted — it nets out every EXECUTED refund by
    # reading the real payments.Refund rows those create. Summing every
    # refund-like portion here *without* a status filter counted an
    # already-executed portion's amount a second time: once via the
    # already-reduced total_collected, and again via this sum — halving
    # the real remaining headroom. Only `pending` (not yet disbursed, so
    # not yet reflected in total_collected) must additively reserve
    # headroom here; an `executed` portion's money has already left and
    # is already accounted for on the other side of the inequality.
    already_refund_committed = await db.scalar(
        select(func.coalesce(func.sum(CreditNoteSettlementPortion.amount), ZERO))
        .join(Invoice, Invoice.id == CreditNoteSettlementPortion.credit_note_id)
        .where(
            Invoice.credit_note_for_id == original_invoice.id,
            CreditNoteSettlementPortion.settlement_type.in_(_REFUND_LIKE_TYPES),
            CreditNoteSettlementPortion.status == "pending",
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

    # DF-15 (GitHub #16): the cap above only bounds the *aggregate* of
    # every refund/pending portion against what was collected on the
    # original invoice as a whole — it never checks that the specific
    # `payment_id` named by each portion actually funded *this* invoice
    # at all. Without this, a refund could be attributed to any payment
    # in the same clinic (another patient's, even), as long as the
    # aggregate cap still holds. Validate clinic/invoice/payment
    # together: each named payment must have a real `InvoicePayment`
    # link to `original_invoice`, and the portions referencing it here
    # (summed, in case more than one references the same payment) must
    # not exceed what that payment actually contributed to this invoice.
    # DF-15 (GitHub #16): the cap above only bounds the *aggregate* of
    # every refund/pending portion against what was collected on the
    # original invoice as a whole — it never checks that the specific
    # `payment_id` named by each portion actually funded *this* invoice
    # at all. Without this, a refund could be attributed to any payment
    # in the same clinic (another patient's, even), as long as the
    # aggregate cap still holds. Validate clinic/invoice/payment
    # together: each named payment must have a real `InvoicePayment`
    # link to `original_invoice`, and the portions referencing it here
    # (summed, in case more than one references the same payment) must
    # not exceed what that payment actually contributed to this invoice.
    requested_by_payment: dict[UUID, Decimal] = {}
    for p in portions:
        if p["settlement_type"] in _REFUND_LIKE_TYPES:
            pid = p["payment_id"]
            requested_by_payment[pid] = requested_by_payment.get(pid, ZERO) + Decimal(
                str(p["amount"])
            )
    for payment_id, requested in requested_by_payment.items():
        funded = await db.scalar(
            select(func.coalesce(func.sum(InvoicePayment.amount), ZERO)).where(
                InvoicePayment.invoice_id == original_invoice.id,
                InvoicePayment.payment_id == payment_id,
                InvoicePayment.clinic_id == clinic_id,
            )
        )
        if funded == ZERO:
            raise CreditNoteSettlementError(
                f"Payment {payment_id} never funded invoice {original_invoice.id} — "
                "cannot refund against an unrelated payment"
            )
        # GitHub #102 (DF-101): this cap only ever compared the CURRENT
        # request's own portions against `funded` — a prior, separately
        # persisted credit note's refund-like portions against the same
        # payment_id were invisible here, so two sequential credit notes
        # could each independently pass this check and jointly commit
        # more of one payment's contribution than it actually funded.
        # Both executed and still-pending prior portions count: unlike
        # the aggregate cap above (where an executed portion is already
        # reflected in total_collected), a single payment's own
        # contribution ceiling never moves — every prior commitment
        # against it, executed or not, permanently eats into it.
        previously_committed = await db.scalar(
            select(func.coalesce(func.sum(CreditNoteSettlementPortion.amount), ZERO))
            .join(Invoice, Invoice.id == CreditNoteSettlementPortion.credit_note_id)
            .where(
                Invoice.credit_note_for_id == original_invoice.id,
                CreditNoteSettlementPortion.settlement_type.in_(_REFUND_LIKE_TYPES),
                CreditNoteSettlementPortion.payment_id == payment_id,
            )
        )
        if previously_committed + requested > funded:
            raise CreditNoteSettlementError(
                f"Refund/pending portions against payment {payment_id} total {requested} "
                f"(plus {previously_committed} already committed by other credit notes), "
                f"more than the {funded} it actually contributed to invoice "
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

        # DF-16 (GitHub #17): 'reapplication' gets the same 'pending'
        # status as a never-executed refund, and for the same reason —
        # its "spend against a future invoice" effect doesn't exist yet
        # (see this model's own docstring), so 'executed' would be a
        # false claim that the value was actually applied somewhere.
        is_unexecuted = settlement_type in ("pending", "reapplication")
        row = CreditNoteSettlementPortion(
            id=uuid4(),
            clinic_id=clinic_id,
            credit_note_id=credit_note.id,
            settlement_type=settlement_type,
            amount=amount,
            status="pending" if is_unexecuted else "executed",
            payment_id=payment_id,
            created_by=created_by,
        )
        db.add(row)
        created.append(row)
        if not is_unexecuted:
            row.executed_by = created_by
            row.executed_at = now

        if settlement_type == "refund":
            payment = await _load_payment(db, clinic_id, payment_id)
            # GitHub #168: build_reversal_settlement_portions flags a
            # portion that drains a payment's entire native-currency
            # headroom - using that exact headroom (resolved by
            # refund_payment itself, under its own lock) avoids the
            # lossy base<->native round-trip _amount_in_payment_currency
            # would otherwise apply to an already-rounded base amount.
            refund_amount = (
                None
                if spec.get("drain_full_native_headroom")
                else _amount_in_payment_currency(amount, payment)
            )
            try:
                refund = await refund_payment(
                    db,
                    clinic_id=clinic_id,
                    payment=payment,
                    amount=refund_amount,
                    # GitHub #168: a safety net for any case the FIFO
                    # allocator's own `drain_full_native_headroom` flag
                    # doesn't cover (refund_amount not None here) — see
                    # `refund_payment`'s own docstring.
                    amount_tolerance=_native_rounding_tolerance(payment)
                    if refund_amount is not None
                    else Decimal("0"),
                    method=spec.get("method") or payment.method,
                    reason_code="credit_note",
                    reason_note=f"Credit note {credit_note.invoice_number or credit_note.id}",
                    refunded_by=created_by,
                )
            except PaymentWorkflowError as exc:
                raise CreditNoteSettlementError(str(exc)) from exc
            row.refund_id = refund.id
        elif settlement_type == "pending":
            # GitHub #182: reserve this amount against the payment's
            # native balance now, at creation time — not just at
            # eventual execution — so an ordinary direct refund made in
            # the meantime can't consume headroom this commitment is
            # counting on. See `reserve_payment_amount`'s own docstring.
            payment = await _load_payment(db, clinic_id, payment_id)
            try:
                await reserve_payment_amount(
                    db,
                    clinic_id=clinic_id,
                    payment=payment,
                    amount=_amount_in_payment_currency(amount, payment),
                )
            except PaymentWorkflowError as exc:
                raise CreditNoteSettlementError(str(exc)) from exc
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
    # DF-14 (GitHub #15): claim this specific portion exclusively before
    # checking its status. The payment-level lock inside `refund_payment`
    # below only caps *cumulative* refunds against the payment's own
    # amount -- it does nothing to stop this same pending portion being
    # executed twice when the payment has enough headroom for both to
    # individually fit under that cap. Re-fetch under FOR UPDATE: the
    # loser blocks here until the winner commits. `populate_existing()`
    # is required, not optional -- the caller already loaded this exact
    # row (router.py does, to 404 before calling this function at all),
    # so it's already in this session's identity map; a plain `select()`
    # against an already-identity-mapped primary key returns that same
    # Python object *unrefreshed*, silently keeping its stale `status`
    # attribute even though the row lock itself genuinely blocked and
    # the underlying DB row really did change underneath it. Confirmed
    # directly: without `populate_existing()`, the lock still serializes
    # correctly (proved with a raw table in isolation) but the loser
    # still reads its own stale cached `status='pending'` and proceeds
    # to double-execute anyway.
    portion = (
        await db.execute(
            select(CreditNoteSettlementPortion)
            .where(CreditNoteSettlementPortion.id == portion.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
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
            amount=_amount_in_payment_currency(portion.amount, payment),
            amount_tolerance=_native_rounding_tolerance(payment),
            # GitHub #182: this exact amount was already reserved on the
            # payment when the pending portion was created above — release
            # it as part of this same locked call so it is never counted
            # against itself (reserved once, spent once).
            release_reservation=_amount_in_payment_currency(portion.amount, payment),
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
        payment_amount, already_refunded, fx_rate_applied = (
            await db.execute(
                select(
                    Payment.amount,
                    func.coalesce(
                        select(func.sum(RefundModel.amount))
                        .where(RefundModel.payment_id == payment_id)
                        .scalar_subquery(),
                        ZERO,
                    ),
                    Payment.fx_rate_applied,
                ).where(Payment.id == payment_id)
            )
        ).one()
        # GitHub #76 (DF-75): `imputed`/`remaining` are base-currency
        # (same units as `credit_note_value`/`InvoicePayment.amount`);
        # `payment_amount`/`already_refunded` are in the payment's own
        # currency. Convert the payment's remaining headroom to base
        # currency before comparing — the mirror image of the
        # base-currency → payment-currency conversion `refund_payment`
        # itself needs, applied via `_amount_in_payment_currency` once
        # this loop's chosen `take` actually reaches `create_settlement`.
        remaining_headroom_base = _base_equivalent(
            payment_amount - already_refunded, fx_rate_applied
        )
        refundable = min(imputed, remaining_headroom_base)
        take = min(remaining, refundable)
        if take > ZERO:
            portion: dict = {
                "settlement_type": "refund",
                "amount": take,
                "payment_id": payment_id,
            }
            # GitHub #168: when this payment's own (rounded)
            # base-currency headroom is the binding constraint, `take`
            # is about to be converted back to this payment's native
            # currency at execution - a lossy round-trip that can
            # overshoot or undershoot the payment's real remaining
            # balance by up to one base-currency minor unit's worth of
            # native currency. Flag it so create_settlement drains the
            # payment's exact native headroom directly instead of
            # re-deriving a (possibly wrong) amount from this rounded
            # base figure.
            if take == remaining_headroom_base:
                portion["drain_full_native_headroom"] = True
            portions.append(portion)
            remaining -= take

    if remaining > ZERO:
        portions.append({"settlement_type": "credit", "amount": remaining})

    return portions
