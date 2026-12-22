"""Billing event handlers.

Transactional (ADR 0019 — declare ``db`` and run inside the payments
module's transaction; a failure rolls the payment back):

* ``payment.allocated`` — reconcile ``invoice_payments`` with the
  payment's budget allocations (issue #178, ``payment_bridge``).
* ``payment.refunded`` — recompute the status of any invoices whose
  ``invoice_payments`` link the refunded Payment (``paid → partial`` /
  ``partial → issued``).

Own-session:

* ``clinic.created`` — create the default invoice / credit-note series so
  the first invoice can be issued without visiting settings.
"""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database import async_session_maker
from app.modules.payments.models import PatientEarnedEntry

from .models import Invoice, InvoiceItem, InvoicePayment
from .service import InvoiceItemService, InvoiceSeriesService
from .settlement import build_reversal_settlement_portions, create_settlement
from .workflow import InvoiceWorkflowService

logger = logging.getLogger(__name__)


def _uuid(value: Any) -> UUID | None:
    try:
        return UUID(str(value)) if value else None
    except (ValueError, TypeError):
        return None


async def on_payment_allocated(data: dict[str, Any], *, db: AsyncSession) -> None:
    """A payment's allocations were created or replaced — mirror them
    onto this budget's invoices (see ``payment_bridge.reconcile_payment``).

    Runs for every allocation row (budget *and* on_account) because a
    reallocation away from a budget must unlink too; the reconcile is
    idempotent so repeated calls per payment are harmless.
    """
    from .payment_bridge import reconcile_payment

    clinic_id, payment_id, actor_id = (
        _uuid(data.get("clinic_id")),
        _uuid(data.get("payment_id")),
        _uuid(data.get("actor_id")),
    )
    if clinic_id is None or payment_id is None or actor_id is None:
        raise ValueError("payment.allocated payload missing clinic_id/payment_id/actor_id")
    context = data.get("context") or {}
    await reconcile_payment(
        db,
        clinic_id=clinic_id,
        payment_id=payment_id,
        actor_id=actor_id,
        prefer_invoice_id=_uuid(context.get("prefer_invoice_id")),
    )


async def on_payment_refunded(data: dict[str, Any], *, db: AsyncSession) -> None:
    """Refund happened upstream — re-evaluate any invoice the payment
    was imputed against, in the same transaction.

    Idempotent: ``recalc_invoice_status`` is a no-op when status
    matches reality.
    """
    clinic_id, payment_id = _uuid(data.get("clinic_id")), _uuid(data.get("payment_id"))
    if clinic_id is None or payment_id is None:
        raise ValueError("payment.refunded payload missing clinic_id/payment_id")

    invoice_ids_q = await db.execute(
        select(InvoicePayment.invoice_id)
        .where(InvoicePayment.payment_id == payment_id, InvoicePayment.clinic_id == clinic_id)
        .distinct()
    )
    invoice_ids = [row[0] for row in invoice_ids_q.all()]
    if not invoice_ids:
        return

    invoices_q = await db.execute(select(Invoice).where(Invoice.id.in_(invoice_ids)))
    for invoice in invoices_q.scalars():
        actor_id = _uuid(data.get("refunded_by")) or invoice.created_by
        await InvoiceWorkflowService.recalc_invoice_status(db, invoice, actor_id=actor_id)


async def on_treatment_reversed(data: dict[str, Any], *, db: AsyncSession) -> None:
    """Handler for ``odontogram.treatment.reversed`` (FIN-13, financial
    architecture program F3/F5/§4).

    A staged/plan-linked treatment can have earned entries across
    *several* invoice lines (one per completed session, each invoiced
    independently) — every one of them must be checked and handled
    together, not just a single direct-completion entry, or a
    multi-session treatment's issued lines would be silently left
    untouched (see payments' own ``on_treatment_reversed`` docstring
    for the full reasoning). Lines are grouped by their invoice first —
    §4's corrected design creates at most one credit note per original
    invoice touched, never one per line.

    All four of §4's cases, per affected invoice:

    * No invoice line was ever linked to one of the treatment's earned
      entries — nothing to do; payments' own subscriber already
      compensated the ledger.
    * Every reversed line on this invoice is still **draft** — remove
      them (safe, not yet fiscal) via the same
      ``InvoiceItemService.delete_item`` the manual delete endpoint
      uses, so hooks/recalculation/`invoiced_quantity` resync all run
      identically.
    * The invoice is **issued/partial/paid** — raise a credit note
      covering exactly the reversed lines, issue it immediately, and
      settle it automatically (F5): the unpaid share of the invoice
      becomes a ``reduction``, the paid share becomes ``credit`` or a
      real ``refund`` per the reversal's own ``settlement_preference``
      (see ``settlement.build_reversal_settlement_portions``).

    Any other invoice status (``voided``/``cancelled``) is a genuinely
    unexpected state this handler does not know how to correct — it
    raises (``HTTPException``, not this module's usual ``ValueError``:
    it is transactional, ADR 0019, so raising rolls back the *entire*
    reversal, including odontogram's own status flip and payments'
    compensating entries, not just this module's own action). Checked
    across *every* affected invoice before mutating any of them, so a
    reversal spanning several invoices never partially applies.
    """
    treatment_id = _uuid(data.get("treatment_id"))
    if treatment_id is None:
        raise ValueError("odontogram.treatment.reversed payload missing treatment_id")
    authorized_by = _uuid(data.get("authorized_by"))
    settlement_preference = data.get("settlement_preference", "credit")

    original_ids = (
        (
            await db.execute(
                select(PatientEarnedEntry.id).where(
                    PatientEarnedEntry.treatment_id == treatment_id,
                    PatientEarnedEntry.reverses_entry_id.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    if not original_ids:
        return

    # GitHub #169: an inactive link (the draft was voided, or soft-
    # deleted while still nominally "draft" — see
    # ``service._active_invoice_clause``) is not something this
    # handler needs to correct — the charge it represented is already
    # gone from every financial total. Without this filter, a treatment
    # whose draft invoice line was voided/deleted independently of the
    # reversal flow would hit this handler's "unexpected status" branch
    # below and raise a false 409, blocking an otherwise-legitimate
    # clinical reversal.
    from .service import _active_invoice_clause

    rows = (
        await db.execute(
            select(InvoiceItem, Invoice)
            .join(Invoice, InvoiceItem.invoice_id == Invoice.id)
            .options(selectinload(Invoice.items))
            .where(InvoiceItem.earned_entry_id.in_(original_ids), _active_invoice_clause())
        )
    ).all()
    if not rows:
        return

    by_invoice: dict[UUID, tuple[Invoice, list[InvoiceItem]]] = {}
    for item, invoice in rows:
        by_invoice.setdefault(invoice.id, (invoice, []))[1].append(item)

    for invoice, _items in by_invoice.values():
        if not (
            InvoiceWorkflowService.can_edit(invoice)
            or invoice.status in ("issued", "partial", "paid")
        ):
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Invoice {invoice.id} is in status {invoice.status!r} — this reversal "
                    "does not know how to correct it. The reversal was not applied."
                ),
            )

    for invoice, items in by_invoice.values():
        if InvoiceWorkflowService.can_edit(invoice):
            for item in items:
                await InvoiceItemService.delete_item(db, item, invoice)
            continue

        credit_note = await InvoiceWorkflowService.create_credit_note(
            db,
            original_invoice=invoice,
            created_by=authorized_by,
            reason=f"Treatment reversal: {data.get('reason', '')}",
            items=[{"invoice_item_id": item.id, "quantity": item.quantity} for item in items],
        )
        credit_note = await InvoiceWorkflowService.issue_invoice(db, credit_note, authorized_by)

        portions = await build_reversal_settlement_portions(
            db,
            clinic_id=invoice.clinic_id,
            original_invoice=invoice,
            credit_note_value=-credit_note.total,
            settlement_preference=settlement_preference,
        )
        if portions:
            await create_settlement(
                db,
                clinic_id=invoice.clinic_id,
                credit_note=credit_note,
                portions=portions,
                created_by=authorized_by,
            )


async def on_clinic_created(data: dict[str, Any]) -> None:
    """Seed ``FAC`` (invoice) + ``RECT`` (credit note) default series.

    Idempotent: skipped when the clinic already has any series.

    own-session (issue #183): ``clinic.created`` is published after
    ``POST /auth/setup`` commits, so there is nothing uncommitted to miss —
    and seeding must not stretch the signup transaction.
    """
    clinic_id_raw = data.get("clinic_id")
    if not clinic_id_raw:
        return
    try:
        clinic_id = UUID(str(clinic_id_raw))
    except (ValueError, TypeError):
        return

    async with async_session_maker() as db:
        try:
            existing = await InvoiceSeriesService.list_series(db, clinic_id, active_only=False)
            if existing:
                return
            await InvoiceSeriesService.create_series(
                db,
                clinic_id,
                {"prefix": "FAC", "series_type": "invoice", "is_default": True},
            )
            await InvoiceSeriesService.create_series(
                db,
                clinic_id,
                {"prefix": "RECT", "series_type": "credit_note", "is_default": True},
            )
            await db.commit()
        except Exception as exc:  # pragma: no cover - defensive
            logger.error("billing.on_clinic_created failed: %s", exc, exc_info=True)
            await db.rollback()
