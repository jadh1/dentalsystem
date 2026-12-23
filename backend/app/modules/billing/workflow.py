"""Invoice workflow service - state machine and status transitions."""

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import EventType, event_bus
from app.modules.budget.pricing import effective_rate_from_line_tax

from .hooks import BillingHookRegistry
from .models import Invoice, InvoiceItem

# Valid status transitions
VALID_TRANSITIONS: dict[str, list[str]] = {
    "draft": ["issued", "voided"],
    "issued": ["paid", "partial", "cancelled"],
    "partial": ["paid", "cancelled"],
    "paid": [],  # Terminal (can emit credit note)
    "cancelled": [],  # Terminal
    "voided": [],  # Terminal
}


class InvoiceWorkflowError(Exception):
    """Exception for workflow validation errors."""

    pass


class InvoiceWorkflowService:
    """Service for invoice status transitions and workflow operations."""

    @staticmethod
    def can_transition(current_status: str, new_status: str) -> bool:
        """Check if a status transition is valid."""
        allowed = VALID_TRANSITIONS.get(current_status, [])
        return new_status in allowed

    @staticmethod
    def can_edit(invoice: Invoice) -> bool:
        """Check if invoice can be edited."""
        return invoice.status == "draft"

    @staticmethod
    def can_issue(invoice: Invoice) -> bool:
        """Check if invoice can be issued."""
        return invoice.status == "draft" and len(invoice.items) > 0

    @staticmethod
    def can_record_payment(invoice: Invoice) -> bool:
        """Check if payment can be recorded for invoice."""
        return invoice.status in ["issued", "partial"]

    @staticmethod
    def can_void(invoice: Invoice) -> bool:
        """Check if invoice can be voided (before issue)."""
        return invoice.status == "draft"

    @staticmethod
    def can_create_credit_note(invoice: Invoice) -> bool:
        """Check if credit note can be created for invoice.

        Credit notes cannot be created for:
        - Invoices that are not issued/partial/paid
        - Invoices that are already credit notes (rectificativas)
        """
        if invoice.credit_note_for_id is not None:
            return False
        return invoice.status in ["issued", "partial", "paid"]

    @staticmethod
    async def assert_within_creditable(db: AsyncSession, credit_note: Invoice) -> None:
        """Refuse a credit note that would credit more than its invoice's total.

        Counts every other live credit note of the same invoice, drafts
        included, so two drafts cannot each take the whole amount. The
        original invoice row is locked first, so concurrent credit notes on
        one invoice are checked one after the other.
        """
        original_total = (
            await db.execute(
                select(Invoice.total)
                .where(
                    Invoice.id == credit_note.credit_note_for_id,
                    Invoice.clinic_id == credit_note.clinic_id,
                )
                .with_for_update()
            )
        ).scalar_one()
        # Credit note totals are negative.
        already_credited = -(
            await db.execute(
                select(func.coalesce(func.sum(Invoice.total), 0)).where(
                    Invoice.credit_note_for_id == credit_note.credit_note_for_id,
                    Invoice.id != credit_note.id,
                    Invoice.status.notin_(("voided", "cancelled")),
                    Invoice.deleted_at.is_(None),
                )
            )
        ).scalar_one()
        remaining = original_total - already_credited
        if -credit_note.total > remaining:
            raise InvoiceWorkflowError(
                f"Credit note of {-credit_note.total} exceeds the amount still creditable "
                f"on this invoice ({remaining}); other credit notes, drafts included, "
                f"already cover {already_credited}"
            )

    @staticmethod
    async def assert_credit_note_quantities_within_line_caps(
        db: AsyncSession, credit_note: Invoice
    ) -> None:
        """GitHub #180 follow-up: re-check the per-original-line quantity cap
        at ISSUE time, not just at the moment the credit note is first
        created.

        `create_credit_note` enforces this cap once, at creation
        (`already_credited_qty`), but nothing re-validated it afterward —
        a draft's line quantity can be grown through the generic
        item-update endpoint with no check at all. `assert_within_
        creditable` (the invoice-wide monetary cap) doesn't help either on
        a multi-line invoice: crediting too many units of one cheap line
        can still sit comfortably under the whole invoice's total. Example:
        a $10 line (qty 1) and a $90 line (qty 1) on a $100 invoice;
        growing a credit-note line for the $10 item to quantity 2 is only
        $20 credited, well under $100, even though no such second unit was
        ever sold.

        Checked at the same point `assert_within_creditable` already is —
        issue time, not at every draft edit — so a draft can still be
        edited freely in between; only issuing commits it, matching that
        cap's own timing exactly.

        Legacy pre-#180 lines with no ``credit_for_item_id`` are skipped,
        same documented exemption the creation-time check already carries.
        """
        own_by_original: dict[UUID, int] = {}
        for credit_item in credit_note.items:
            if credit_item.credit_for_item_id is not None:
                own_by_original[credit_item.credit_for_item_id] = (
                    own_by_original.get(credit_item.credit_for_item_id, 0) + credit_item.quantity
                )
        if not own_by_original:
            return

        other_rows = (
            await db.execute(
                select(InvoiceItem.credit_for_item_id, func.sum(InvoiceItem.quantity))
                .join(Invoice, Invoice.id == InvoiceItem.invoice_id)
                .where(
                    Invoice.clinic_id == credit_note.clinic_id,
                    Invoice.credit_note_for_id == credit_note.credit_note_for_id,
                    Invoice.id != credit_note.id,
                    Invoice.status.notin_(("voided", "cancelled")),
                    Invoice.deleted_at.is_(None),
                    InvoiceItem.credit_for_item_id.in_(own_by_original.keys()),
                )
                .group_by(InvoiceItem.credit_for_item_id)
            )
        ).all()
        already_by_others: dict[UUID, int] = {row[0]: int(row[1]) for row in other_rows}

        original_rows = (
            await db.execute(
                select(InvoiceItem.id, InvoiceItem.quantity).where(
                    InvoiceItem.clinic_id == credit_note.clinic_id,
                    InvoiceItem.id.in_(own_by_original.keys()),
                )
            )
        ).all()
        original_quantity: dict[UUID, int] = {row[0]: row[1] for row in original_rows}

        for original_id, own_qty in own_by_original.items():
            already = already_by_others.get(original_id, 0)
            cap = original_quantity[original_id]
            if already + own_qty > cap:
                raise InvoiceWorkflowError(
                    f"This credit note credits {own_qty} unit(s) of item {original_id}; "
                    f"combined with {already} already credited by other active credit "
                    f"notes, that exceeds the original line's own quantity ({cap})"
                )

    @staticmethod
    async def issue_invoice(
        db: AsyncSession,
        invoice: Invoice,
        issued_by: UUID,
        issue_date: date | None = None,
        hook_callback=None,
        today: date | None = None,
    ) -> Invoice:
        """Issue an invoice or credit note (transition from draft to issued).

        For regular invoices:
            - Status changes to "issued"
            - balance_due is set to the total amount

        For credit notes (rectificativas):
            - Status changes to "issued"
            - balance_due is NEGATIVE (represents credit in patient's favor)
            - Original invoice status is NOT changed (both documents coexist)
            - Country-specific hooks can modify original invoice if needed

        Args:
            db: Database session
            invoice: Invoice or credit note to issue
            issued_by: User ID issuing the invoice
            issue_date: Issue date (defaults to ``today``)
            hook_callback: Optional compliance hook callback for regular invoices.
                          For credit notes, use on_credit_note_issued hook instead.
            today: The clinic's calendar date (``clinic_today``). Used for the
                default issue date and the year in the number, so the two
                always agree. Defaults to the server's date.

        Returns:
            Updated invoice with "issued" status

        Raises:
            InvoiceWorkflowError: If transition is not valid

        See Also:
            create_credit_note: For creating credit notes in draft status
            hooks.BillingComplianceHook.on_credit_note_issued: For country-specific behavior
        """
        if not InvoiceWorkflowService.can_issue(invoice):
            if invoice.status != "draft":
                raise InvoiceWorkflowError(f"Cannot issue invoice from status '{invoice.status}'")
            if not invoice.items:
                raise InvoiceWorkflowError("Cannot issue empty invoice")

        # Snapshot billing data from patient (drafts don't store it)
        if invoice.billing_name is None:
            from sqlalchemy import select

            from app.modules.patients.models import Patient

            result = await db.execute(select(Patient).where(Patient.id == invoice.patient_id))
            patient = result.scalar_one_or_none()
            if not patient:
                raise InvoiceWorkflowError("Patient not found")

            # Snapshot billing data from patient
            invoice.billing_name = patient.effective_billing_name
            invoice.billing_tax_id = patient.effective_billing_tax_id
            invoice.billing_address = patient.billing_address
            invoice.billing_email = patient.billing_email or patient.email

        # CUR-08: snapshot the legal denomination at issue time, once.
        # A credit note already inherited this at creation (see
        # create_credit_note) — never overwritten here even if this is
        # its first issue, so it keeps tracking the original invoice.
        if invoice.currency is None:
            from app.core.utils.currency import effective_currency

            invoice.currency = effective_currency(invoice.clinic)

        # Validate billing data completeness.
        #
        # ``billing_tax_id`` is required by default for plain invoicing, but
        # delegated to the country compliance hook when one is registered
        # for the clinic — Spanish Verifactu, for example, accepts F2
        # simplified invoices without recipient NIF up to 400 €. The hook
        # already ran ``validate_before_issue`` upstream, so when a hook
        # is in charge we trust its decision and skip the strict default.
        billing_errors = []
        if not invoice.billing_name:
            billing_errors.append("billing_name is required")
        if not invoice.billing_tax_id:
            clinic = invoice.clinic
            hook = BillingHookRegistry.get_for_clinic(clinic) if clinic else None
            if hook is None:
                billing_errors.append("billing_tax_id is required (update patient billing info)")
        if billing_errors:
            raise InvoiceWorkflowError(
                f"Cannot issue invoice: incomplete billing data. {', '.join(billing_errors)}"
            )

        if invoice.credit_note_for_id is not None:
            await InvoiceWorkflowService.assert_within_creditable(db, invoice)
            await InvoiceWorkflowService.assert_credit_note_quantities_within_line_caps(db, invoice)

        # Assign invoice number if not already assigned (drafts don't have numbers)
        if invoice.invoice_number is None:
            from .service import InvoiceNumberService, InvoiceSeriesService

            # Determine series to use
            series_id = invoice.series_id
            if not series_id:
                # Get default series based on invoice type
                series_type = "credit_note" if invoice.credit_note_for_id else "invoice"
                series = await InvoiceSeriesService.get_default_series(
                    db, invoice.clinic_id, series_type
                )
                if not series:
                    raise InvoiceWorkflowError(f"No default {series_type} series configured")
                series_id = series.id

            # Generate number
            (
                invoice_number,
                sequential_number,
                fiscal_year,
            ) = await InvoiceNumberService.generate_number(
                db, invoice.clinic_id, series_id, today=today
            )
            invoice.invoice_number = invoice_number
            invoice.sequential_number = sequential_number
            invoice.fiscal_year = fiscal_year
            invoice.series_id = series_id

        previous_status = invoice.status
        invoice.status = "issued"
        invoice.issue_date = issue_date or today or date.today()
        invoice.issued_by = issued_by

        # Calculate due date if not set
        if not invoice.due_date:
            from datetime import timedelta

            invoice.due_date = invoice.issue_date + timedelta(days=invoice.payment_term_days)

        # ``total_paid`` and ``balance_due`` are computed on read from
        # ``invoice_payments`` (see ``compute_paid_summary``). No state to
        # initialize here.

        # Execute compliance hook if provided
        if hook_callback:
            compliance_data = await hook_callback(invoice, db)
            if compliance_data:
                invoice.compliance_data = invoice.compliance_data or {}
                invoice.compliance_data.update(compliance_data)

        # Add history
        from .service import InvoiceHistoryService

        await InvoiceHistoryService.add_entry(
            db,
            clinic_id=invoice.clinic_id,
            invoice_id=invoice.id,
            action="issued",
            changed_by=issued_by,
            previous_state={"status": previous_status},
            new_state={
                "status": "issued",
                "issue_date": invoice.issue_date.isoformat(),
                "due_date": invoice.due_date.isoformat() if invoice.due_date else None,
            },
        )

        # =======================================================================
        # Credit Note (Rectificativa) Special Logic
        # =======================================================================
        #
        # When issuing a credit note, the following applies:
        #
        # 1. ORIGINAL INVOICE: Does NOT change status.
        #    - Both invoices are valid fiscal documents that coexist.
        #    - The patient's balance is calculated by summing all invoices.
        #    - This is the standard behavior in most countries (Spain, EU, USA, UK).
        #
        # 2. CREDIT NOTE: Stays in "issued" status with NEGATIVE balance.
        #    - total: negative amount (e.g., -100.00)
        #    - total_paid: 0.00 (nothing has been paid yet)
        #    - balance_due: negative (e.g., -100.00) = credit in patient's favor
        #
        # 3. BALANCE CALCULATION:
        #    - Patient balance = sum of all invoice balance_due values
        #    - Positive = patient owes money
        #    - Negative = clinic owes patient (refund or credit for future)
        #
        # 4. COUNTRY-SPECIFIC BEHAVIOR:
        #    - Some countries (e.g., Mexico, Argentina) may require cancelling
        #      the original invoice. This should be handled by the compliance
        #      hook (on_credit_note_issued) which receives both invoices and
        #      can modify the original invoice's status if required.
        #
        # =======================================================================
        if invoice.credit_note_for_id:
            # Credit note stays in "issued" status. Its negative ``total``
            # already represents the credit in the patient's favour; no
            # cached paid columns exist anymore.

            # Add history to original invoice (informational, no status change)
            from sqlalchemy import select

            result = await db.execute(
                select(Invoice).where(Invoice.id == invoice.credit_note_for_id)
            )
            original_invoice = result.scalar_one_or_none()
            if original_invoice:
                await InvoiceHistoryService.add_entry(
                    db,
                    clinic_id=original_invoice.clinic_id,
                    invoice_id=original_invoice.id,
                    action="credit_note_issued",
                    changed_by=issued_by,
                    previous_state={},
                    new_state={
                        "credit_note_id": str(invoice.id),
                        "credit_note_number": invoice.invoice_number,
                        "credit_note_total": str(invoice.total),
                    },
                    notes="Credit note issued. Original invoice status unchanged.",
                )

        await db.flush()

        await event_bus.publish(
            EventType.INVOICE_ISSUED,
            {
                "clinic_id": str(invoice.clinic_id),
                "invoice_id": str(invoice.id),
                "patient_id": str(invoice.patient_id),
                "invoice_number": invoice.invoice_number,
                "total": str(invoice.total) if invoice.total is not None else None,
                "issued_by": str(issued_by),
                "occurred_at": datetime.now(UTC).isoformat(),
            },
        )

        # B34: credit_note.issued had zero publishers before this — the
        # INVOICE_ISSUED event above fires identically for a regular
        # invoice and a credit note, so a dedicated event is needed for
        # any subscriber that only cares about the credit-note case (the
        # patient-facing notification in particular).
        if invoice.credit_note_for_id:
            await event_bus.publish(
                EventType.CREDIT_NOTE_ISSUED,
                {
                    "clinic_id": str(invoice.clinic_id),
                    "credit_note_id": str(invoice.id),
                    "credit_note_number": invoice.invoice_number,
                    "original_invoice_id": str(invoice.credit_note_for_id),
                    "original_invoice_number": original_invoice.invoice_number
                    if original_invoice
                    else None,
                    "patient_id": str(invoice.patient_id),
                    "total": str(invoice.total) if invoice.total is not None else None,
                    # GitHub #380: the issued document's own currency
                    # (CUR-08 snapshot), not the clinic's *current*
                    # setting — without it, the notifications handler
                    # fell back to whatever currency the clinic happens
                    # to be on *right now*, which can silently relabel
                    # an unchanged amount (e.g. a real EUR total shown
                    # as USD) if the clinic's currency changed since.
                    "currency": invoice.currency,
                    "issued_by": str(issued_by),
                    "occurred_at": datetime.now(UTC).isoformat(),
                },
                db=db,
            )

        # Anticipos already collected on the quote land on this invoice
        # now (issue #178). May flip it straight to ``paid``.
        if invoice.credit_note_for_id is None:
            from .payment_bridge import sweep_budget_into_invoice

            await sweep_budget_into_invoice(db, invoice=invoice, actor_id=issued_by)

        return invoice

    @staticmethod
    async def update_billing_party(
        db: AsyncSession,
        invoice: Invoice,
        *,
        new_name: str | None,
        new_tax_id: str | None,
        new_address: dict | None,
        expected_updated_at: datetime | None,
        changed_by: UUID,
    ) -> Invoice:
        """Edit billing-party fields on an issued invoice with compliance gate.

        Drafts: open editing (no fiscal commitment yet).

        Issued + compliance hook present: only allowed when the hook's
        latest fiscal record reports a correctable state. For Verifactu
        that means ``rejected`` / ``failed_validation`` — AEAT never
        registered the original data, so the spec admits Subsanación
        with corrected data. ``accepted`` invoices require a credit
        note instead and are rejected here.

        On success, triggers the compliance hook's regenerate path so
        the user does not have to re-trigger from the compliance queue.
        """

        if expected_updated_at is not None and invoice.updated_at is not None:
            # Treat both as UTC; the DB stores TIMESTAMPTZ so updated_at
            # is timezone-aware. The frontend echoes whatever was served.
            if abs((invoice.updated_at - expected_updated_at).total_seconds()) > 1:
                raise InvoiceWorkflowError("concurrent edit detected — refresh and try again")

        if invoice.status != "draft":
            hook = BillingHookRegistry.get_for_clinic(invoice.clinic) if invoice.clinic else None
            if hook is None:
                raise InvoiceWorkflowError(
                    f"Cannot edit billing party on invoice with status '{invoice.status}'"
                )
            allowed, reason = await hook.can_edit_billing_party(invoice, db)
            if not allowed:
                raise InvoiceWorkflowError(
                    reason or "Edición no permitida por la normativa de cumplimiento de este país."
                )

        previous = {
            "billing_name": invoice.billing_name,
            "billing_tax_id": invoice.billing_tax_id,
            "billing_address": invoice.billing_address,
        }
        if new_name is not None:
            invoice.billing_name = new_name.strip() or None
        if new_tax_id is not None:
            invoice.billing_tax_id = new_tax_id.strip().upper() or None
        if new_address is not None:
            invoice.billing_address = new_address

        from .service import InvoiceHistoryService

        await InvoiceHistoryService.add_entry(
            db,
            clinic_id=invoice.clinic_id,
            invoice_id=invoice.id,
            action="billing_party_updated",
            changed_by=changed_by,
            previous_state=previous,
            new_state={
                "billing_name": invoice.billing_name,
                "billing_tax_id": invoice.billing_tax_id,
                "billing_address": invoice.billing_address,
            },
        )

        await db.flush()

        # Auto-regenerate compliance record so the user does not have
        # to chase the compliance queue. Drafts have no fiscal record
        # yet; the hook signals a no-op via the default impl.
        if invoice.status != "draft":
            hook = BillingHookRegistry.get_for_clinic(invoice.clinic) if invoice.clinic else None
            if hook is not None:
                regenerated = await hook.regenerate_after_party_change(invoice, db)
                if regenerated:
                    # New dict, not an in-place update: plain JSONB only
                    # persists on reassignment.
                    invoice.compliance_data = {**(invoice.compliance_data or {}), **regenerated}

        return invoice

    @staticmethod
    async def void_invoice(
        db: AsyncSession,
        invoice: Invoice,
        voided_by: UUID,
        reason: str | None = None,
    ) -> Invoice:
        """Void an invoice (only allowed for drafts)."""
        if not InvoiceWorkflowService.can_void(invoice):
            raise InvoiceWorkflowError(f"Cannot void invoice from status '{invoice.status}'")

        previous_status = invoice.status
        invoice.status = "voided"
        invoice.deleted_at = datetime.now(UTC)

        # Add history
        from .service import InvoiceHistoryService, resync_invoiced_quantities_for_invoice

        await InvoiceHistoryService.add_entry(
            db,
            clinic_id=invoice.clinic_id,
            invoice_id=invoice.id,
            action="voided",
            changed_by=voided_by,
            previous_state={"status": previous_status},
            new_state={"status": "voided", "reason": reason},
        )

        await db.flush()
        await resync_invoiced_quantities_for_invoice(db, invoice)

        return invoice

    @staticmethod
    async def recalc_invoice_status(
        db: AsyncSession,
        invoice: Invoice,
        *,
        actor_id: UUID,
    ) -> str:
        """Recalculate ``invoice.status`` from current invoice_payments.

        Called by the billing-side orchestration endpoint (after creating
        a Payment + InvoicePayment via the payments module) and by the
        ``payment.refunded`` event handler. Returns the new status.

        - ``balance_due <= 0`` → ``paid`` (also emits ``INVOICE_PAID``).
        - ``0 < total_paid < total`` → ``partial``.
        - ``total_paid <= 0`` → ``issued`` (no payment registered).
        Never moves a ``draft`` / ``cancelled`` / ``voided`` invoice.
        """
        from .service import InvoiceHistoryService, compute_paid_summary

        total_paid, balance_due = await compute_paid_summary(db, invoice.clinic_id, invoice.id)

        if invoice.status in ("draft", "cancelled", "voided"):
            return invoice.status

        previous_status = invoice.status
        if balance_due <= Decimal("0.00") and invoice.total > 0:
            invoice.status = "paid"
        elif total_paid > 0:
            invoice.status = "partial"
        else:
            invoice.status = "issued"

        if invoice.status != previous_status:
            await InvoiceHistoryService.add_entry(
                db,
                clinic_id=invoice.clinic_id,
                invoice_id=invoice.id,
                action="status_recomputed",
                changed_by=actor_id,
                previous_state={"status": previous_status},
                new_state={
                    "status": invoice.status,
                    "total_paid": str(total_paid),
                    "balance_due": str(balance_due),
                },
            )
            await db.flush()

            if invoice.status == "paid":
                await event_bus.publish(
                    EventType.INVOICE_PAID,
                    {
                        "clinic_id": str(invoice.clinic_id),
                        "invoice_id": str(invoice.id),
                        "patient_id": str(invoice.patient_id),
                        "invoice_number": invoice.invoice_number,
                        "total": str(invoice.total),
                        "total_paid": str(total_paid),
                        "occurred_at": datetime.now(UTC).isoformat(),
                    },
                )

        return invoice.status

    @staticmethod
    async def create_credit_note(
        db: AsyncSession,
        original_invoice: Invoice,
        created_by: UUID,
        reason: str,
        items: list[dict] | None = None,
        series_id: UUID | None = None,
    ) -> Invoice:
        """Create a credit note (rectificativa) for an invoice in draft status.

        The credit note is created in draft status so it can be reviewed and
        edited before being issued via issue_invoice().

        IMPORTANT - Fiscal treatment:
            - The original invoice does NOT change status when the credit note
              is issued. Both documents are valid and coexist.
            - The patient's balance is calculated by summing all invoices
              (original + credit notes). A negative balance means the clinic
              owes the patient (refund or credit for future invoices).
            - This is the standard behavior in most countries (Spain, EU, UK, USA).
            - For countries that require cancelling the original invoice
              (e.g., Mexico, Argentina), use the on_credit_note_issued hook.

        Args:
            db: Database session
            original_invoice: Invoice to rectify
            created_by: User creating the credit note
            reason: Reason for the credit note
            items: Optional list of items to rectify (partial credit note).
                   If None, rectifies the entire invoice amount.
            series_id: Optional series ID for credit note (uses default if not provided)

        Returns:
            New credit note invoice in draft status

        See Also:
            issue_invoice: To issue the credit note after editing
            hooks.BillingComplianceHook.on_credit_note_issued: For country-specific behavior
        """
        if not InvoiceWorkflowService.can_create_credit_note(original_invoice):
            raise InvoiceWorkflowError(
                f"Cannot create credit note for invoice with status '{original_invoice.status}'"
            )

        from .service import InvoiceService, resync_invoiced_quantities_for_invoice

        # Create credit note in draft status WITHOUT assigning number
        # Number will be assigned when the credit note is issued via issue_invoice()
        # The series_id can be pre-selected but number is generated on issue
        credit_note = Invoice(
            clinic_id=original_invoice.clinic_id,
            patient_id=original_invoice.patient_id,
            invoice_number=None,  # Assigned when issued
            series_id=series_id,  # Can be pre-selected, defaults to credit_note series on issue
            sequential_number=None,  # Assigned when issued
            credit_note_for_id=original_invoice.id,
            status="draft",
            payment_term_days=0,
            billing_name=original_invoice.billing_name,
            billing_tax_id=original_invoice.billing_tax_id,
            billing_address=original_invoice.billing_address,
            billing_email=original_invoice.billing_email,
            # CUR-08: inherited at creation, not deferred to this credit
            # note's own issue time — a credit note must always preserve
            # the denomination of the document it corrects, even if the
            # clinic's currency changes in between. `None` only for a
            # pre-CUR-08 original invoice that was never snapshotted;
            # falls back to the clinic's current currency at this credit
            # note's own issue time, same as any other draft.
            currency=original_invoice.currency,
            internal_notes=f"Nota de crédito por: {reason}",
            public_notes=f"Rectificación de factura {original_invoice.invoice_number}",
            created_by=created_by,
        )
        db.add(credit_note)
        await db.flush()

        # GitHub #180: cap credited quantity *per original invoice line*,
        # not just the invoice-wide monetary cap below. Without this, two
        # separate credit notes (or two selections in the same one) can
        # each independently fit the aggregate monetary cap while jointly
        # crediting more units of one specific line than it ever had.
        # Aggregate ACTIVE (non-void/cancelled, non-deleted) credited
        # quantity per original invoice-item id across every existing
        # credit note of this invoice — ``credit_for_item_id`` (below) is
        # the real link; a legacy pre-#180 credit note has it ``NULL`` and
        # is simply invisible to this specific per-line cap (it still
        # counts fully against the monetary cap as before).
        existing_rows = (
            await db.execute(
                select(InvoiceItem.credit_for_item_id, func.sum(InvoiceItem.quantity))
                .join(Invoice, Invoice.id == InvoiceItem.invoice_id)
                .where(
                    Invoice.credit_note_for_id == original_invoice.id,
                    Invoice.id != credit_note.id,
                    Invoice.status.notin_(("voided", "cancelled")),
                    Invoice.deleted_at.is_(None),
                    InvoiceItem.credit_for_item_id.is_not(None),
                )
                .group_by(InvoiceItem.credit_for_item_id)
            )
        ).all()
        already_credited_qty: dict[UUID, int] = {row[0]: int(row[1]) for row in existing_rows}

        def _build_credit_item(
            original_item: InvoiceItem, quantity: int, display_order: int
        ) -> InvoiceItem:
            # §10 / original discount is frozen at the ORIGINAL item's own
            # quantity; a partial reversal crediting fewer units than the
            # original line must prorate the discount by the same
            # quantity ratio — otherwise the full line discount gets
            # applied again on every partial reversal of the same line.
            ratio = Decimal(quantity) / Decimal(original_item.quantity)
            discount_value = (
                (original_item.discount_value * ratio).quantize(Decimal("0.01"))
                if original_item.discount_value is not None
                and original_item.discount_type == "absolute"
                else original_item.discount_value
            )
            credit_item = InvoiceItem(
                clinic_id=original_invoice.clinic_id,
                invoice_id=credit_note.id,
                budget_item_id=original_item.budget_item_id,
                catalog_item_id=original_item.catalog_item_id,
                credit_for_item_id=original_item.id,
                description=original_item.description,
                internal_code=original_item.internal_code,
                unit_price=-original_item.unit_price,  # Negative
                quantity=quantity,
                discount_type=original_item.discount_type,
                discount_value=discount_value,
                vat_type_id=original_item.vat_type_id,
                vat_rate=original_item.vat_rate,
                vat_exempt_reason=original_item.vat_exempt_reason,
                tooth_number=original_item.tooth_number,
                surfaces=original_item.surfaces,
                display_order=display_order,
            )
            db.add(credit_item)
            # Reverse exactly what was actually charged (§10): derive
            # whether tax applied from the *original* item's own
            # already-computed line_tax, never the organization's
            # *current* taxation_enabled — a credit note must reverse
            # the historical charge, not re-price it under today's
            # policy, which could disagree with what was charged if
            # the flag changed in between.
            return credit_item

        # Create credit note items (negative amounts)
        if items:
            # Partial credit note: only specified items
            for item_spec in items:
                original_item = next(
                    (i for i in original_invoice.items if i.id == item_spec["invoice_item_id"]),
                    None,
                )
                if not original_item:
                    raise InvoiceWorkflowError(
                        f"Item {item_spec['invoice_item_id']} not found in original invoice"
                    )

                quantity = item_spec.get("quantity") or original_item.quantity
                already = already_credited_qty.get(original_item.id, 0)
                if already + quantity > original_item.quantity:
                    raise InvoiceWorkflowError(
                        f"Credit note quantity ({quantity}) plus already-credited quantity "
                        f"({already}) exceeds original line quantity ({original_item.quantity}) "
                        f"for item {original_item.id}"
                    )
                already_credited_qty[original_item.id] = already + quantity

                credit_item = _build_credit_item(
                    original_item, quantity, original_item.display_order
                )
                original_taxed = effective_rate_from_line_tax(original_item) != 0
                await InvoiceService.calculate_item_totals(
                    credit_item, taxation_enabled=original_taxed
                )
        else:
            # Full credit note: all items
            for idx, original_item in enumerate(original_invoice.items):
                already = already_credited_qty.get(original_item.id, 0)
                if already > 0:
                    raise InvoiceWorkflowError(
                        f"Item {original_item.id} already has {already} unit(s) credited by "
                        "another active credit note — a full credit note cannot also claim it"
                    )
                already_credited_qty[original_item.id] = original_item.quantity
                credit_item = _build_credit_item(original_item, original_item.quantity, idx)
                # Same reasoning as the partial-credit-note branch above —
                # reverse what was actually charged, not today's policy.
                original_taxed = effective_rate_from_line_tax(original_item) != 0
                await InvoiceService.calculate_item_totals(
                    credit_item, taxation_enabled=original_taxed
                )

        await db.flush()

        # Calculate credit note totals
        await InvoiceService.recalculate_totals(db, credit_note)
        await InvoiceWorkflowService.assert_within_creditable(db, credit_note)

        # Add history to credit note
        from .service import InvoiceHistoryService

        await InvoiceHistoryService.add_entry(
            db,
            clinic_id=credit_note.clinic_id,
            invoice_id=credit_note.id,
            action="created",
            changed_by=created_by,
            new_state={
                "status": "draft",
                "credit_note_for": original_invoice.invoice_number,
                "reason": reason,
            },
        )

        await db.flush()
        await resync_invoiced_quantities_for_invoice(db, credit_note)

        return credit_note
