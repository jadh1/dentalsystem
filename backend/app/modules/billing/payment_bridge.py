"""Budget ↔ invoice bridge (issue #178, ADR 0019).

Rule: *money allocated to a budget is money for that budget's invoices.*
Whenever a payment's allocations change (``payment.allocated``) or an
invoice is issued from a budget, billing reconciles its own
``invoice_payments`` rows so the invoice axis mirrors the allocation
axis — FIFO over the budget's open invoices, capped by each balance
due, inside the caller's transaction.

Everything here is idempotent: it compares the *objective* (Σ budget
allocations of the payment) with the *current* imputations and only
moves the difference. Payments allocated ``on_account`` are left alone
by design (ADR 0010) — they are the patient's credit until reassigned.
"""

from __future__ import annotations

from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.budget.models import Budget
from app.modules.payments.models import Payment as PaymentModel
from app.modules.payments.models import PaymentAllocation
from app.modules.payments.models import Refund as RefundModel
from app.modules.payments.workflow import (
    PaymentWorkflowError,
    release_reserved_advances_for_budget,
)

from .models import CreditNoteSettlementPortion, Invoice, InvoicePayment
from .service import compute_paid_summary
from .workflow import InvoiceWorkflowService

ZERO = Decimal("0.00")


async def lock_budget(db: AsyncSession, clinic_id: UUID, budget_id: UUID) -> None:
    """Serialize every imputation touching ``budget_id``.

    Lock order everywhere is *budget row → invoice rows* so two cobros
    on the same budget (one from the invoice page, one from the quote)
    can't deadlock across each other's invoice locks.
    """
    await db.execute(
        select(Budget.id)
        .where(Budget.id == budget_id, Budget.clinic_id == clinic_id)
        .with_for_update()
    )


async def _open_invoices(
    db: AsyncSession, clinic_id: UUID, budget_id: UUID, prefer_invoice_id: UUID | None
) -> list[Invoice]:
    """Issued/partial invoices of a budget, locked, in imputation order.

    Rows are locked in a stable order (issue_date, created_at, id); the
    preferred invoice — the one the user is collecting on — is then
    moved to the front so the cobro lands where reception expects it,
    remainder FIFO.
    """
    result = await db.execute(
        select(Invoice)
        .where(
            Invoice.clinic_id == clinic_id,
            Invoice.budget_id == budget_id,
            Invoice.status.in_(("issued", "partial")),
            Invoice.credit_note_for_id.is_(None),
            Invoice.deleted_at.is_(None),
        )
        .order_by(Invoice.issue_date, Invoice.created_at, Invoice.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    invoices = list(result.scalars().all())
    if prefer_invoice_id is not None:
        invoices.sort(key=lambda inv: inv.id != prefer_invoice_id)  # stable: preferred first
    return invoices


async def reconcile_payment(
    db: AsyncSession,
    *,
    clinic_id: UUID,
    payment_id: UUID,
    actor_id: UUID,
    prefer_invoice_id: UUID | None = None,
) -> None:
    """Make ``invoice_payments`` for ``payment_id`` mirror its budget allocations.

    For every budget the payment targets *or used to target* (still has
    links to that budget's invoices): impute the shortfall FIFO over the
    budget's open invoices, or unlink the excess LIFO. Invoices whose
    ``budget_id`` is NULL (manual invoices linked by the billing
    orchestrator) are never touched. Recomputes the status of every
    invoice whose links changed.

    GitHub #183: a manual invoice's explicit ``InvoicePayment`` link
    (created alongside an ``on_account`` allocation of the same amount —
    see ``router.py``'s manual-payment path) is invisible to the budget
    reconciliation below by design, but that money is still committed.
    If the payment is reallocated away from ``on_account`` without that
    commitment being honored, the manual invoice's link and a brand-new
    budget-invoice link can both claim the same cash. Reject outright
    rather than silently double-book: the caller must first release the
    manual invoice's own payment/link before reassigning that money
    elsewhere.
    """
    manual_committed = await db.scalar(
        select(func.coalesce(func.sum(InvoicePayment.amount), ZERO))
        .join(Invoice, Invoice.id == InvoicePayment.invoice_id)
        .where(
            InvoicePayment.clinic_id == clinic_id,
            InvoicePayment.payment_id == payment_id,
            Invoice.budget_id.is_(None),
            Invoice.deleted_at.is_(None),
            Invoice.status.notin_(("voided", "cancelled")),
        )
    )
    if manual_committed > ZERO:
        on_account_total = await db.scalar(
            select(func.coalesce(func.sum(PaymentAllocation.amount), ZERO)).where(
                PaymentAllocation.clinic_id == clinic_id,
                PaymentAllocation.payment_id == payment_id,
                PaymentAllocation.target_type == "on_account",
            )
        )
        if on_account_total < manual_committed:
            raise PaymentWorkflowError(
                f"Payment {payment_id} has {manual_committed} committed to a manual invoice "
                f"via an explicit link, but only {on_account_total} remains allocated "
                "on_account after this change — release the manual invoice's payment first"
            )

    objective_rows = await db.execute(
        select(PaymentAllocation.budget_id, func.sum(PaymentAllocation.amount))
        .where(
            PaymentAllocation.clinic_id == clinic_id,
            PaymentAllocation.payment_id == payment_id,
            PaymentAllocation.target_type == "budget",
        )
        .group_by(PaymentAllocation.budget_id)
    )
    objective: dict[UUID, Decimal] = {row[0]: row[1] for row in objective_rows.all()}

    # GitHub #190: `objective`/`current`/`remaining` above are GROSS —
    # this payment's own allocation amount, before any refund. A link's
    # `amount` is later netted AGAIN by `compute_paid_summary`'s own
    # refund-ratio adjustment (`refunded * imputed / payment.amount`)
    # whenever anything reads the invoice's paid/due figures. Capping a
    # NEW link directly at the invoice's NET `balance_due` (mixing a
    # gross quantity with a net one) applies that same refund ratio
    # twice — once implicitly here, once again every time
    # `compute_paid_summary` runs — permanently under-crediting the
    # invoice and, because the shortfall stays visible as more
    # "remaining" on a later idempotent re-run, growing on each repeat
    # call instead of converging. Scale the cap back up by this
    # payment's own refund ratio so the GROSS amount linked nets to
    # exactly `balance_due`, not a refund-ratio multiple short of it.
    payment_amount = await db.scalar(
        select(PaymentModel.amount).where(PaymentModel.id == payment_id)
    )
    refunded_total = await db.scalar(
        select(func.coalesce(func.sum(RefundModel.amount), ZERO)).where(
            RefundModel.payment_id == payment_id
        )
    )
    refund_ratio = (refunded_total / payment_amount) if payment_amount > ZERO else ZERO

    linked_rows = await db.execute(
        select(InvoicePayment, Invoice.budget_id)
        .join(Invoice, Invoice.id == InvoicePayment.invoice_id)
        .where(
            InvoicePayment.clinic_id == clinic_id,
            InvoicePayment.payment_id == payment_id,
            Invoice.budget_id.is_not(None),
        )
        .order_by(InvoicePayment.created_at, InvoicePayment.id)
    )
    linked: dict[UUID, list[InvoicePayment]] = defaultdict(list)
    for link, budget_id in linked_rows.all():
        linked[budget_id].append(link)

    touched: set[UUID] = set()
    for budget_id in sorted(objective.keys() | linked.keys()):  # stable lock order
        await lock_budget(db, clinic_id, budget_id)
        target = objective.get(budget_id, ZERO)
        current = sum((link.amount for link in linked[budget_id]), ZERO)

        if target > current:
            remaining = target - current
            for invoice in await _open_invoices(db, clinic_id, budget_id, prefer_invoice_id):
                _, balance_due = await compute_paid_summary(db, clinic_id, invoice.id)
                if balance_due <= ZERO:
                    continue
                if refund_ratio >= 1:
                    # Fully refunded payment: any gross amount nets to
                    # zero, so there is no gross figure that funds any
                    # part of balance_due — take whatever's left purely
                    # to keep the gross objective/current bookkeeping
                    # itself consistent.
                    gross_needed = remaining
                else:
                    gross_needed = (balance_due / (Decimal("1") - refund_ratio)).quantize(
                        Decimal("0.01"), rounding=ROUND_HALF_UP
                    )
                take = min(remaining, gross_needed)
                if take <= ZERO:
                    continue
                db.add(
                    InvoicePayment(
                        clinic_id=clinic_id,
                        invoice_id=invoice.id,
                        payment_id=payment_id,
                        amount=take,
                        created_by=actor_id,
                    )
                )
                touched.add(invoice.id)
                remaining -= take
                if remaining <= ZERO:
                    break
            # Anything left stays on the budget until more of it is invoiced.

        elif target < current:
            excess = current - target
            # GitHub #186: a pending credit-note refund was reserved
            # against THIS payment on the strength of its funding link
            # to THIS original invoice (`settlement.py`'s own
            # `previously_committed`/`funded` checks, at creation time).
            # Shrinking or removing that link here — purely because the
            # payment's budget allocations changed — would strand that
            # reservation: at execution time nothing re-checks the link
            # still exists, so the refund still executes against a
            # payment that, per this reallocation, no longer funds the
            # invoice it was reserved for. Release from whichever links
            # have unreserved room first (still LIFO among those); only
            # after every link is floored at its own reservation do we
            # reject the reallocation outright, for however much excess
            # still can't be released.
            for link in reversed(linked[budget_id]):  # LIFO
                if excess <= ZERO:
                    break
                reserved_floor = await db.scalar(
                    select(func.coalesce(func.sum(CreditNoteSettlementPortion.amount), ZERO))
                    .join(Invoice, Invoice.id == CreditNoteSettlementPortion.credit_note_id)
                    .where(
                        Invoice.credit_note_for_id == link.invoice_id,
                        CreditNoteSettlementPortion.payment_id == payment_id,
                        CreditNoteSettlementPortion.status == "pending",
                    )
                )
                releasable = link.amount - reserved_floor
                if releasable <= ZERO:
                    continue
                take = min(excess, releasable)
                touched.add(link.invoice_id)
                if link.amount - take <= ZERO:
                    await db.delete(link)
                else:
                    link.amount -= take
                excess -= take

            if excess > ZERO:
                raise PaymentWorkflowError(
                    f"Cannot release {excess} from payment {payment_id}'s budget {budget_id} "
                    "allocation — the remaining invoice link(s) are floored by pending "
                    "credit-note refunds reserved against them"
                )

    if not touched:
        return
    await db.flush()

    invoices = await db.execute(select(Invoice).where(Invoice.id.in_(list(touched))))
    for invoice in invoices.scalars():
        await InvoiceWorkflowService.recalc_invoice_status(db, invoice, actor_id=actor_id)


async def sweep_budget_into_invoice(db: AsyncSession, *, invoice: Invoice, actor_id: UUID) -> None:
    """On issue: pull anticipos already collected on the budget into this invoice.

    Reconciles every payment that has an allocation to ``invoice.budget_id``,
    oldest first, preferring the freshly issued invoice. No-op for
    invoices without a budget.

    SET-01 (financial architecture program F4): before the ordinary
    budget-allocation sweep below, release every on-account allocation
    reserved for this exact budget — this is the one point "a reservation
    applies only when its named target is actually billed" is enforced.
    Releasing converts each reserved row into a plain ``target_type=
    'budget'`` allocation, so it's picked up by the very same FIFO sweep
    immediately below, with no second FIFO mechanism.
    """
    if invoice.budget_id is None:
        return
    await lock_budget(db, invoice.clinic_id, invoice.budget_id)
    await release_reserved_advances_for_budget(
        db, clinic_id=invoice.clinic_id, budget_id=invoice.budget_id, actor_id=actor_id
    )
    rows = await db.execute(
        select(PaymentAllocation.payment_id)
        .where(
            PaymentAllocation.clinic_id == invoice.clinic_id,
            PaymentAllocation.budget_id == invoice.budget_id,
            PaymentAllocation.target_type == "budget",
        )
        .group_by(PaymentAllocation.payment_id)
        .order_by(func.min(PaymentAllocation.created_at))
    )
    for (payment_id,) in rows.all():
        await reconcile_payment(
            db,
            clinic_id=invoice.clinic_id,
            payment_id=payment_id,
            actor_id=actor_id,
            prefer_invoice_id=invoice.id,
        )
