"""Billing module service layer - business logic."""

from collections.abc import Iterable
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import and_, case, desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from app.core.i18n_names import catalog_name
from app.core.list_query import parse_sort
from app.core.utils.dates import clinic_today_for
from app.core.utils.taxation import taxation_enabled_for_clinic
from app.modules.payments.models import PatientEarnedEntry
from app.modules.payments.models import Payment as PaymentModel
from app.modules.payments.models import Refund as RefundModel

from .hooks import BillingHookRegistry
from .models import (
    CreditNoteSettlementPortion,
    Invoice,
    InvoiceHistory,
    InvoiceItem,
    InvoicePayment,
    InvoiceSeries,
    InvoiceSeriesHistory,
)


def active_invoice_link_clause():
    """GitHub #169 (DIR-01 follow-up): the one predicate for "this
    ``InvoiceItem.earned_entry_id`` link still counts" - used
    identically everywhere a link's *current* liveness matters: blocking
    re-linking (``create_from_earned_entry``), the "uninvoiced" query
    (``list_uninvoiced_earned_entries``), patient receivables
    (``PatientReceivableService``), and which invoice a treatment
    reversal is allowed to act on (``events.on_treatment_reversed``).

    Before this, each of those four sites checked a different (or no)
    subset of invoice state: a *voided* link blocked re-linking forever
    even though voiding clearly meant "this never happened"; a
    soft-deleted *draft* link did too, since ``delete_invoice`` only
    sets ``deleted_at`` and never touches ``status`` (it stays
    ``"draft"``) - so ``status``-only checks (as the receivable query's
    draft-manual bucket used) missed it, while an unscoped "any matching
    row" check (as the re-link guard and uninvoiced query used) wrongly
    caught it. A later treatment reversal could then find that same
    stale, inactive link's invoice and reject with 409, never reaching
    the real one.

    ``status`` excludes ``voided``/``cancelled`` (terminal, "never
    happened" states - ``cancelled`` is set directly by a country
    compliance hook, hooks.py, without touching ``deleted_at``, so the
    status check is required even though ``voided`` also sets it).
    ``deleted_at IS NULL`` additionally excludes a soft-deleted draft,
    which keeps its ``status`` unchanged. Matches the established
    inline pattern already used for the credit-note cap check
    (``InvoiceWorkflowService.create_credit_note``'s already-creditable
    sum), now factored out and reused everywhere a link's liveness
    matters.
    """
    return and_(
        Invoice.status.notin_(("voided", "cancelled")),
        Invoice.deleted_at.is_(None),
    )


async def _budget_linked_discount_for_quantity(
    db: AsyncSession, clinic_id: UUID, budget_item: Any, quantity: int
) -> tuple[str | None, Decimal | None]:
    """GitHub #179: re-derive a budget-linked invoice line's discount
    from the FROZEN accepted-quote terms for a given ``quantity`` — the
    exact same formula ``InvoiceService.create_from_budget`` uses when
    first creating the line. ``budget_item.line_discount`` and the
    quote's global-discount share are both fixed regardless of which
    quantity is being invoiced; only the proration ratio
    (``quantity / budget_item.quantity``, the budget item's own FULL
    quantity, never any invoice's prior quantity) changes. Call this
    again whenever a budget-linked line's quantity changes post-creation
    instead of leaving the discount amount stale from whatever quantity
    it was originally prorated at.

    ``clinic_id`` scopes the budget lookup explicitly rather than
    trusting ``budget_item.budget_id`` alone — this codebase's
    tenant-isolation structural guard (``test_tenant_scope_convention
    .py``) requires it, and it's real defense in depth: a data-
    integrity bug elsewhere could otherwise let this cross a tenant
    boundary.
    """
    from app.modules.budget.models import Budget
    from app.modules.budget.pricing import EffectiveRateView, allocate_global_discount

    budget = (
        await db.execute(
            select(Budget)
            .where(Budget.id == budget_item.budget_id, Budget.clinic_id == clinic_id)
            .options(selectinload(Budget.items))
        )
    ).scalar_one()
    global_shares = dict(
        zip(
            (str(bi.id) for bi in budget.items),
            allocate_global_discount(
                budget.global_discount_type,
                budget.global_discount_value,
                [EffectiveRateView(bi) for bi in budget.items],
            ),
            strict=True,
        )
    )
    global_share = global_shares[str(budget_item.id)]
    line_discount = Decimal(str(budget_item.line_discount or 0)) + global_share
    if global_share == 0 and budget_item.discount_type == "percentage":
        return "percentage", budget_item.discount_value
    if line_discount > 0:
        ratio = Decimal(quantity) / Decimal(budget_item.quantity)
        return "absolute", (line_discount * ratio).quantize(Decimal("0.01"))
    return None, None


# Public sort field → SQL column. balance_due is computed (not stored),
# so it's not in this list; the frontend handles balance ordering
# client-side over the current page when needed.
_INVOICE_SORT_ALLOW = {
    "issue_date": Invoice.issue_date,
    "due_date": Invoice.due_date,
    "total": Invoice.total,
    "created_at": Invoice.created_at,
    "invoice_number": Invoice.invoice_number,
}
_INVOICE_SORT_DEFAULT = "created_at:desc"

# --- VAT legal notes for the invoice PDF -----------------------------------


async def vat_legal_notes_for_invoice(
    db: AsyncSession, clinic_id: UUID, invoice: Invoice
) -> list[str]:
    """Distinct ``VatType.legal_note`` texts for the invoice's lines.

    Statutory clauses the PDF must print — e.g. the Spanish dental
    exemption (art. 20.Uno.5º LIVA) carried by the exempt VAT type
    (#204). ``catalog`` is in ``manifest.depends``.
    """
    from app.modules.catalog.models import VatType

    vat_type_ids = {item.vat_type_id for item in invoice.items if item.vat_type_id}
    if not vat_type_ids:
        return []
    rows = await db.execute(
        select(VatType.legal_note)
        .where(
            VatType.clinic_id == clinic_id,
            VatType.id.in_(vat_type_ids),
            VatType.legal_note.is_not(None),
            VatType.legal_note != "",
        )
        .distinct()
        .order_by(VatType.legal_note)
    )
    return [row[0] for row in rows.all()]


# --- Invoice ↔ Payment computed summary -----------------------------------


async def _reduction_totals_for_invoices(
    db: AsyncSession, clinic_id: UUID, invoice_ids: list[UUID]
) -> dict[UUID, Decimal]:
    """FIN-06: Σ executed ``reduction``-type credit-note settlement
    portions per *original* invoice id — the one settlement type with a
    direct effect on ``balance_due`` (it lowers what's still owed,
    distinct from a payment, which is why it's never added to
    ``total_paid``/``net_paid`` itself).
    """
    if not invoice_ids:
        return {}
    rows = await db.execute(
        select(Invoice.credit_note_for_id, func.sum(CreditNoteSettlementPortion.amount))
        .join(Invoice, Invoice.id == CreditNoteSettlementPortion.credit_note_id)
        .where(
            CreditNoteSettlementPortion.clinic_id == clinic_id,
            CreditNoteSettlementPortion.settlement_type == "reduction",
            Invoice.credit_note_for_id.in_(invoice_ids),
        )
        .group_by(Invoice.credit_note_for_id)
    )
    return {row[0]: row[1] for row in rows.all()}


async def compute_paid_summary(
    db: AsyncSession, clinic_id: UUID, invoice_id: UUID
) -> tuple[Decimal, Decimal]:
    """Return ``(total_paid, balance_due)`` for an invoice.

    ``total_paid`` is the sum of ``InvoicePayment.amount`` on this
    invoice minus the proportional share of any refunds on the linked
    payments. The proportional share is
    ``refund.amount * imputed_amount / payment.amount`` summed across
    refunds and invoice-payment links. ``balance_due`` additionally
    subtracts any executed ``reduction``-type credit-note settlement
    against this invoice (FIN-06) — a write-down of what's owed, never
    counted as if it were a payment.
    """
    reduction = (await _reduction_totals_for_invoices(db, clinic_id, [invoice_id])).get(
        invoice_id, Decimal("0")
    )

    # Sum of imputed amounts per linked payment for this invoice.
    rows = await db.execute(
        select(InvoicePayment.payment_id, func.sum(InvoicePayment.amount))
        .where(
            InvoicePayment.clinic_id == clinic_id,
            InvoicePayment.invoice_id == invoice_id,
        )
        .group_by(InvoicePayment.payment_id)
    )
    imputed_per_payment: dict[UUID, Decimal] = {row[0]: row[1] for row in rows.all()}

    if not imputed_per_payment:
        # Need the invoice.total to compute balance_due.
        total_row = await db.execute(
            select(Invoice.total).where(Invoice.id == invoice_id, Invoice.clinic_id == clinic_id)
        )
        total = total_row.scalar_one_or_none() or Decimal("0.00")
        return Decimal("0.00"), total - reduction

    payment_ids = list(imputed_per_payment.keys())

    payment_rows = await db.execute(
        select(PaymentModel.id, PaymentModel.amount).where(PaymentModel.id.in_(payment_ids))
    )
    payment_amount: dict[UUID, Decimal] = {row[0]: row[1] for row in payment_rows.all()}

    refund_rows = await db.execute(
        select(RefundModel.payment_id, func.coalesce(func.sum(RefundModel.amount), Decimal("0")))
        .where(RefundModel.payment_id.in_(payment_ids))
        .group_by(RefundModel.payment_id)
    )
    refunded_per_payment: dict[UUID, Decimal] = {row[0]: row[1] for row in refund_rows.all()}

    net_paid = Decimal("0.00")
    for pid, imputed in imputed_per_payment.items():
        full_amount = payment_amount.get(pid, imputed)
        refunded = refunded_per_payment.get(pid, Decimal("0"))
        # Proportional share of refunds affecting this invoice link.
        if full_amount > 0:
            adjustment = refunded * (imputed / full_amount)
        else:  # pragma: no cover - defensive
            adjustment = Decimal("0")
        net_paid += imputed - adjustment

    total_row = await db.execute(
        select(Invoice.total).where(Invoice.id == invoice_id, Invoice.clinic_id == clinic_id)
    )
    invoice_total = total_row.scalar_one_or_none() or Decimal("0.00")
    return net_paid, invoice_total - net_paid - reduction


class InvoiceNumberService:
    """Service for generating invoice numbers."""

    @staticmethod
    async def generate_number(
        db: AsyncSession,
        clinic_id: UUID,
        series_id: UUID,
        today: date | None = None,
    ) -> tuple[str, int, int]:
        """Generate the next invoice number for a series.

        Handles yearly reset if configured.

        Args:
            db: Database session
            clinic_id: Clinic ID
            series_id: Series ID
            today: The clinic's calendar date (``clinic_today``); its year
                goes into the number. Defaults to the server's date.

        Returns:
            Tuple of (invoice_number, sequential_number, fiscal_year). The
            sequential is unique per (series, fiscal_year): a
            ``reset_yearly`` series starts again at 1 each year.

        Example:
            "FAC-2024-0001", 1, 2024
        """
        # Get series with lock for update
        result = await db.execute(
            select(InvoiceSeries)
            .where(
                InvoiceSeries.id == series_id,
                InvoiceSeries.clinic_id == clinic_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        series = result.scalar_one_or_none()

        if not series:
            raise ValueError(f"Series {series_id} not found")

        if not series.is_active:
            raise ValueError(f"Series {series.prefix} is not active")

        current_year = (today or date.today()).year

        # Check for yearly reset
        if series.reset_yearly and series.last_reset_year != current_year:
            series.current_number = 0
            series.last_reset_year = current_year

        # Increment number
        series.current_number += 1
        sequential_number = series.current_number

        # Format invoice number
        invoice_number = f"{series.prefix}-{current_year}-{sequential_number:04d}"

        await db.flush()

        return invoice_number, sequential_number, current_year


class InvoiceSeriesService:
    """Service for invoice series management."""

    @staticmethod
    async def list_series(
        db: AsyncSession,
        clinic_id: UUID,
        series_type: str | None = None,
        active_only: bool = True,
    ) -> list[InvoiceSeries]:
        """List invoice series for a clinic."""
        query = select(InvoiceSeries).where(InvoiceSeries.clinic_id == clinic_id)

        if series_type:
            query = query.where(InvoiceSeries.series_type == series_type)

        if active_only:
            query = query.where(InvoiceSeries.is_active.is_(True))

        query = query.order_by(InvoiceSeries.series_type, InvoiceSeries.prefix)

        result = await db.execute(query)
        return list(result.scalars().all())

    @staticmethod
    async def get_default_series(
        db: AsyncSession,
        clinic_id: UUID,
        series_type: str,
    ) -> InvoiceSeries | None:
        """Get default series for a type."""
        result = await db.execute(
            select(InvoiceSeries).where(
                InvoiceSeries.clinic_id == clinic_id,
                InvoiceSeries.series_type == series_type,
                InvoiceSeries.is_default.is_(True),
                InvoiceSeries.is_active.is_(True),
            )
        )
        return result.scalar_one_or_none()

    @staticmethod
    async def create_series(
        db: AsyncSession,
        clinic_id: UUID,
        data: dict,
    ) -> InvoiceSeries:
        """Create a new invoice series."""
        # If this is default, unset other defaults
        if data.get("is_default"):
            await db.execute(
                select(InvoiceSeries)
                .where(
                    InvoiceSeries.clinic_id == clinic_id,
                    InvoiceSeries.series_type == data["series_type"],
                    InvoiceSeries.is_default.is_(True),
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            # SQLAlchemy will handle the update when we flush

        series = InvoiceSeries(
            clinic_id=clinic_id,
            prefix=data["prefix"],
            series_type=data["series_type"],
            description=data.get("description"),
            reset_yearly=data.get("reset_yearly", True),
            is_default=data.get("is_default", False),
            # Clinic-local year, not the server's UTC year — a series
            # created near the clinic's own New Year's local midnight
            # must seed the year it will actually reset against
            # (timezone architecture review finding).
            last_reset_year=(await clinic_today_for(db, clinic_id)).year,
        )
        db.add(series)
        await db.flush()

        return series

    @staticmethod
    async def update_series(
        db: AsyncSession,
        series: InvoiceSeries,
        data: dict,
        changed_by: UUID | None = None,
    ) -> InvoiceSeries:
        """Update an invoice series."""
        previous_state = {
            "prefix": series.prefix,
            "description": series.description,
            "reset_yearly": series.reset_yearly,
            "is_default": series.is_default,
            "is_active": series.is_active,
        }

        # If setting as default, unset others
        if data.get("is_default") and not series.is_default:
            result = await db.execute(
                select(InvoiceSeries).where(
                    InvoiceSeries.clinic_id == series.clinic_id,
                    InvoiceSeries.series_type == series.series_type,
                    InvoiceSeries.is_default.is_(True),
                    InvoiceSeries.id != series.id,
                )
            )
            for other_series in result.scalars().all():
                other_series.is_default = False

        if "prefix" in data and data["prefix"] is not None:
            series.prefix = data["prefix"]
        if "description" in data:
            series.description = data["description"]
        if "reset_yearly" in data:
            series.reset_yearly = data["reset_yearly"]
        if "is_default" in data:
            series.is_default = data["is_default"]
        if "is_active" in data:
            series.is_active = data["is_active"]

        await db.flush()

        # Log change if changed_by provided
        if changed_by:
            new_state = {
                "prefix": series.prefix,
                "description": series.description,
                "reset_yearly": series.reset_yearly,
                "is_default": series.is_default,
                "is_active": series.is_active,
            }
            await InvoiceSeriesHistoryService.add_entry(
                db,
                clinic_id=series.clinic_id,
                series_id=series.id,
                action="updated",
                changed_by=changed_by,
                previous_state=previous_state,
                new_state=new_state,
            )

        return series

    @staticmethod
    async def reset_series_counter(
        db: AsyncSession,
        series: InvoiceSeries,
        new_number: int,
        changed_by: UUID,
    ) -> InvoiceSeries:
        """Reset series counter to a new number.

        Validates that new_number > max(sequential_number) for invoices in this
        series — within the current year when the series resets yearly, since
        last year's sequentials no longer compete with this year's.
        """
        query = select(func.max(Invoice.sequential_number)).where(
            Invoice.series_id == series.id,
            Invoice.clinic_id == series.clinic_id,
        )
        if series.reset_yearly:
            query = query.where(Invoice.fiscal_year == series.last_reset_year)
        max_result = await db.execute(query)
        max_sequential = max_result.scalar() or 0

        if new_number <= max_sequential:
            raise ValueError(
                f"New number must be greater than {max_sequential} (highest existing invoice number)"
            )

        previous_number = series.current_number
        series.current_number = new_number

        await db.flush()

        # Log the reset
        await InvoiceSeriesHistoryService.add_entry(
            db,
            clinic_id=series.clinic_id,
            series_id=series.id,
            action="reset",
            changed_by=changed_by,
            previous_state={"current_number": previous_number},
            new_state={"current_number": new_number},
            notes=f"Counter reset from {previous_number} to {new_number}",
        )

        return series


class InvoiceSeriesHistoryService:
    """Service for invoice series audit log."""

    @staticmethod
    async def add_entry(
        db: AsyncSession,
        clinic_id: UUID,
        series_id: UUID,
        action: str,
        changed_by: UUID,
        previous_state: dict | None = None,
        new_state: dict | None = None,
        notes: str | None = None,
    ) -> InvoiceSeriesHistory:
        """Add a history entry for a series change."""
        entry = InvoiceSeriesHistory(
            clinic_id=clinic_id,
            series_id=series_id,
            action=action,
            changed_by=changed_by,
            changed_at=datetime.now(UTC),
            previous_state=previous_state,
            new_state=new_state,
            notes=notes,
        )
        db.add(entry)
        await db.flush()
        return entry

    @staticmethod
    async def list_history(
        db: AsyncSession,
        clinic_id: UUID,
        series_id: UUID,
    ) -> list[InvoiceSeriesHistory]:
        """List history entries for a series."""
        result = await db.execute(
            select(InvoiceSeriesHistory)
            .where(
                InvoiceSeriesHistory.clinic_id == clinic_id,
                InvoiceSeriesHistory.series_id == series_id,
            )
            .options(joinedload(InvoiceSeriesHistory.user))
            .order_by(desc(InvoiceSeriesHistory.changed_at))
        )
        return list(result.scalars().all())


class InvoiceHistoryService:
    """Service for invoice audit log."""

    @staticmethod
    async def add_entry(
        db: AsyncSession,
        clinic_id: UUID,
        invoice_id: UUID,
        action: str,
        changed_by: UUID,
        previous_state: dict | None = None,
        new_state: dict | None = None,
        notes: str | None = None,
    ) -> InvoiceHistory:
        """Add a history entry for an invoice."""
        entry = InvoiceHistory(
            clinic_id=clinic_id,
            invoice_id=invoice_id,
            action=action,
            changed_by=changed_by,
            changed_at=datetime.now(UTC),
            previous_state=previous_state,
            new_state=new_state,
            notes=notes,
        )
        db.add(entry)
        await db.flush()
        return entry

    @staticmethod
    async def list_history(
        db: AsyncSession,
        clinic_id: UUID,
        invoice_id: UUID,
    ) -> list[InvoiceHistory]:
        """List history entries for an invoice."""
        result = await db.execute(
            select(InvoiceHistory)
            .where(
                InvoiceHistory.clinic_id == clinic_id,
                InvoiceHistory.invoice_id == invoice_id,
            )
            .options(joinedload(InvoiceHistory.user))
            .order_by(desc(InvoiceHistory.changed_at))
        )
        return list(result.scalars().all())


async def _clinic_vat_rate(db: AsyncSession, clinic_id: UUID, vat_type_id: UUID) -> Decimal:
    """The rate of one of this clinic's VAT types.

    An id that isn't the clinic's used to be stored with a silent 0 % rate
    when it named another clinic's type, or fail as a 500 (FK) when unknown.
    """
    rate, _legal_note = await _clinic_vat_type_fields(db, clinic_id, vat_type_id)
    return rate


async def _clinic_vat_type_fields(
    db: AsyncSession, clinic_id: UUID, vat_type_id: UUID
) -> tuple[Decimal, str | None]:
    """``(rate, legal_note)`` of one of this clinic's VAT types (FIN-10).

    ``legal_note`` is the structural exemption-reason source for
    ``InvoiceItem.vat_exempt_reason`` on a direct/manual line — snapshotted
    here, same moment as ``vat_rate``, never re-derived live later.
    """
    from app.modules.catalog.models import VatType

    row = (
        await db.execute(
            select(VatType.rate, VatType.legal_note).where(
                VatType.id == vat_type_id, VatType.clinic_id == clinic_id
            )
        )
    ).first()
    if row is None:
        raise ValueError("VAT type not found")
    return row[0], row[1]


async def _check_clinic_catalog_item(db: AsyncSession, clinic_id: UUID, item_id: UUID) -> None:
    from app.modules.catalog.models import TreatmentCatalogItem

    found = await db.scalar(
        select(TreatmentCatalogItem.id).where(
            TreatmentCatalogItem.id == item_id, TreatmentCatalogItem.clinic_id == clinic_id
        )
    )
    if found is None:
        raise ValueError("Catalog item not found")


class InvoiceItemService:
    """Service for invoice item operations."""

    @staticmethod
    async def create_item(
        db: AsyncSession,
        clinic_id: UUID,
        invoice: Invoice,
        data: dict,
    ) -> InvoiceItem:
        """Create an invoice item."""
        # Get VAT rate from VAT type if provided. This is the item's
        # stored classification, snapshotted as-is regardless of the
        # org's taxation_enabled flag (§10) — only calculate_item_totals
        # below respects that flag, never this snapshot.
        vat_rate = Decimal("0")
        # FIN-10: callers always pass this key (routers call
        # `.model_dump()` without `exclude_unset`), so "key present" can't
        # distinguish "explicitly blank" from "never set" — auto-fill
        # from the VAT type's own legal_note whenever the caller didn't
        # supply a real (non-empty) value of their own.
        vat_exempt_reason = data.get("vat_exempt_reason") or None
        if data.get("vat_type_id"):
            vat_rate, legal_note = await _clinic_vat_type_fields(db, clinic_id, data["vat_type_id"])
            if not vat_exempt_reason:
                vat_exempt_reason = legal_note
        if data.get("catalog_item_id"):
            await _check_clinic_catalog_item(db, clinic_id, data["catalog_item_id"])

        item = InvoiceItem(
            clinic_id=clinic_id,
            invoice_id=invoice.id,
            catalog_item_id=data.get("catalog_item_id"),
            description=data["description"],
            internal_code=data.get("internal_code"),
            unit_price=Decimal(str(data["unit_price"])),
            quantity=data.get("quantity", 1),
            discount_type=data.get("discount_type"),
            discount_value=Decimal(str(data["discount_value"]))
            if data.get("discount_value")
            else None,
            vat_type_id=data.get("vat_type_id"),
            vat_rate=vat_rate,
            vat_exempt_reason=vat_exempt_reason,
            tooth_number=data.get("tooth_number"),
            surfaces=data.get("surfaces"),
            display_order=data.get("display_order", 0),
        )
        db.add(item)

        # Calculate line totals
        taxation_enabled = await taxation_enabled_for_clinic(db, clinic_id)
        await InvoiceService.calculate_item_totals(item, taxation_enabled=taxation_enabled)

        await db.flush()

        # Recalculate invoice totals
        await InvoiceService.recalculate_totals(db, invoice)

        return item

    @staticmethod
    async def create_from_earned_entry(
        db: AsyncSession,
        clinic_id: UUID,
        invoice: Invoice,
        earned_entry_id: UUID,
    ) -> InvoiceItem:
        """DIR-01 (financial architecture program F3): link an invoice
        line directly to a ``PatientEarnedEntry`` — a direct, budget-free
        treatment with nothing else to invoice from. Mirrors
        ``create_from_budget``'s shape, scaled down to one line.

        §2's "invoice issuance is a pure linking operation": this never
        mutates or deletes the earned entry — it only ever creates a new
        ``InvoiceItem`` whose ``earned_entry_id`` points at it. "Already
        invoiced" is answered by whether *any* invoice item already
        references this entry (checked below), never by a field on the
        entry itself — see the model's own docstring for why the
        direction has to be this way (ADR 0010: billing depends on
        payments, never the reverse).

        Tax: the entry's own frozen ``vat_rate`` (DIR-01's new column —
        the rate that applied when the treatment was actually priced) is
        used as-is, never re-derived from the catalog item today. A
        legacy entry with no ``vat_rate`` (recorded before this column
        existed, or a session-keyed entry — not yet plumbed) invoices at
        0%, the same convention an existing manual line with no VAT info
        already uses.
        """
        entry = (
            await db.execute(
                select(PatientEarnedEntry).where(
                    PatientEarnedEntry.id == earned_entry_id,
                    PatientEarnedEntry.clinic_id == clinic_id,
                )
            )
        ).scalar_one_or_none()
        if entry is None:
            raise ValueError("Earned entry not found")

        # GitHub #81 (DF-80): a FIN-13 compensating entry
        # (`reverses_entry_id` set) represents a reversal correction,
        # not new billable work — invoicing it directly would bill a
        # negative-amount line with no originating treatment of its
        # own. And an original entry that has since been reversed (some
        # *other* entry's `reverses_entry_id` points back at this one)
        # must not be invoiced either — the treatment it represents no
        # longer stands, even though it was never invoiced before the
        # reversal landed.
        if entry.reverses_entry_id is not None:
            raise ValueError("Cannot invoice a reversal compensation entry directly")
        reversed_by = (
            await db.execute(
                select(PatientEarnedEntry.id)
                .where(PatientEarnedEntry.reverses_entry_id == entry.id)
                .limit(1)
            )
        ).first()
        if reversed_by is not None:
            raise ValueError("This treatment has been reversed and can no longer be invoiced")

        # GitHub #79 (DF-78): a direct-treatment invoice line must stay
        # attributed to the same patient as the earned entry it links —
        # without this check, linking an entry from patient A onto an
        # invoice already addressed to patient B would bill B for a
        # treatment A actually received.
        if entry.patient_id != invoice.patient_id:
            raise ValueError("Earned entry belongs to a different patient than this invoice")

        # GitHub #169: only an ACTIVE link blocks re-linking - a link
        # whose invoice was voided or soft-deleted means "this never
        # happened" for billing purposes, and must not permanently
        # strand the entry as uninvoiceable.
        already_invoiced = (
            await db.execute(
                select(InvoiceItem.id)
                .join(Invoice, Invoice.id == InvoiceItem.invoice_id)
                .where(InvoiceItem.earned_entry_id == entry.id, active_invoice_link_clause())
                .limit(1)
            )
        ).first()
        if already_invoiced is not None:
            raise ValueError("This treatment has already been invoiced")

        description = entry.description
        if not description and entry.catalog_item_id is not None:
            from app.modules.catalog.models import TreatmentCatalogItem

            catalog_item = await db.get(TreatmentCatalogItem, entry.catalog_item_id)
            if catalog_item is not None:
                description = catalog_name(catalog_item.names or {})
        description = description or "Treatment"

        item = InvoiceItem(
            clinic_id=clinic_id,
            invoice_id=invoice.id,
            earned_entry_id=entry.id,
            catalog_item_id=entry.catalog_item_id,
            description=description,
            unit_price=entry.amount,
            quantity=1,
            vat_rate=entry.vat_rate or Decimal("0"),
            display_order=0,
        )
        db.add(item)

        taxation_enabled = await taxation_enabled_for_clinic(db, clinic_id)
        await InvoiceService.calculate_item_totals(item, taxation_enabled=taxation_enabled)

        await db.flush()
        await InvoiceService.recalculate_totals(db, invoice)

        return item

    @staticmethod
    async def list_uninvoiced_earned_entries(
        db: AsyncSession, clinic_id: UUID, patient_id: UUID
    ) -> list[PatientEarnedEntry]:
        """§3's live query: a direct, budget-free treatment is billable
        the instant its ``PatientEarnedEntry`` commits — no sweep, no
        lag. Returns every entry for this patient with no invoice item
        referencing it yet, newest first.

        **Patient-scoped only, by design — not a clinic-wide aggregate.**
        This is "what can reception invoice for this patient right now,"
        the same thing a budget-linked quote's own Collect/Invoice screen
        already shows. It must never be exposed as a clinic- or
        org-level "earned vs. invoiced" total: `payments/CLAUDE.md`'s own
        standing gotcha forbids exactly that ("Reports must not subtract
        paid from invoiced or earned from invoiced... exposing that diff
        documents the operative and is a stopper for adoption", ADR
        0010) — a clinic legitimately leaves some treatments off the
        books by patient preference, and this query exists to help bill
        the ones staff *do* want invoiced, not to audit the gap.

        GitHub #81 (DF-80): excludes two shapes that are never new
        billable work. A FIN-13 compensating entry (``reverses_entry_id``
        set) is a reversal correction, not a treatment of its own — left
        in, it would surface as an invoiceable negative-amount line with
        no linked service. And an original entry some *other* entry's
        ``reverses_entry_id`` points back at has been reversed — even if
        it was never invoiced before the reversal landed, the treatment
        it represents no longer stands and must not become billable.
        """
        # GitHub #169: only an ACTIVE link makes an entry "already
        # invoiced" - a link to a voided or soft-deleted invoice means
        # "this never happened," and the entry must become invoiceable
        # again rather than being permanently excluded.
        invoiced_subquery = (
            select(InvoiceItem.earned_entry_id)
            .join(Invoice, Invoice.id == InvoiceItem.invoice_id)
            .where(InvoiceItem.earned_entry_id.is_not(None), active_invoice_link_clause())
        )
        reversed_subquery = select(PatientEarnedEntry.reverses_entry_id).where(
            PatientEarnedEntry.reverses_entry_id.is_not(None)
        )
        result = await db.execute(
            select(PatientEarnedEntry)
            .where(
                PatientEarnedEntry.clinic_id == clinic_id,
                PatientEarnedEntry.patient_id == patient_id,
                PatientEarnedEntry.reverses_entry_id.is_(None),
                PatientEarnedEntry.id.not_in(invoiced_subquery),
                PatientEarnedEntry.id.not_in(reversed_subquery),
            )
            .order_by(PatientEarnedEntry.performed_at.desc())
        )
        return list(result.scalars().all())

    @staticmethod
    async def update_item(
        db: AsyncSession,
        clinic_id: UUID,
        item: InvoiceItem,
        invoice: Invoice,
        data: dict,
    ) -> InvoiceItem:
        """Update an invoice item."""
        # GitHub #181: a credit-note line's price/discount are derived
        # (signed, frozen proportionally to the original being reversed
        # — see `InvoiceWorkflowService.create_credit_note`), never
        # freely editable through this generic path. Quantity edits stay
        # allowed — growing/shrinking a draft credit note's selected
        # quantity is checked against its own original line's cap at
        # ISSUE time (GitHub #180 follow-up,
        # `assert_credit_note_quantities_within_line_caps`), the same
        # timing `assert_within_creditable`'s aggregate monetary cap
        # already uses — a draft may be edited freely in between; only
        # issuing commits it.
        if invoice.credit_note_for_id is not None and (
            ("unit_price" in data and data["unit_price"] is not None)
            or "discount_type" in data
            or "discount_value" in data
        ):
            raise ValueError(
                "A credit-note line's price/discount cannot be edited directly — "
                "it is derived from the original line it reverses"
            )

        # GitHub #177: a metadata-only edit (description, display order)
        # must never re-price the line under today's tax/discount policy
        # — only an edit that actually touches a price-affecting field
        # does. Checked BEFORE mutating anything below, against the raw
        # payload, so a reorder-only PUT leaves every stored amount
        # (line_subtotal/line_discount/line_tax/line_total) untouched.
        price_affecting = bool(
            {
                "unit_price",
                "quantity",
                "discount_type",
                "discount_value",
                "vat_type_id",
                "vat_exempt_reason",
            }
            & data.keys()
        )

        # GitHub #170 (draft-edit half) / #179: a budget-linked line's
        # quantity increase must be revalidated against the budget's
        # real remaining capacity — excluding this row's own current
        # quantity, under the same lock `create_from_budget` takes — not
        # just resynced after the fact. A decrease never needs this
        # check. When quantity changes and the discount wasn't also
        # explicitly supplied in this same request, re-derive it from
        # the frozen accepted-quote terms for the NEW quantity instead
        # of leaving it stale from whatever quantity it was prorated at
        # before.
        new_quantity = data.get("quantity")
        if (
            item.budget_item_id is not None
            and new_quantity is not None
            and new_quantity != item.quantity
            # A credit-note line's quantity is capped by the ORIGINAL
            # line it reverses (GitHub #180, enforced in
            # `InvoiceWorkflowService.create_credit_note`), never by the
            # budget item's own remaining capacity — a credit note
            # doesn't consume budget quantity, it releases it. Applying
            # this ordinary-invoice capacity check to a credit-note line
            # would wrongly block growing a draft credit note's quantity
            # within its own, already-enforced cap.
            and invoice.credit_note_for_id is None
        ):
            from app.modules.budget.models import BudgetItem

            from .payment_bridge import lock_budget

            budget_item = (
                await db.execute(select(BudgetItem).where(BudgetItem.id == item.budget_item_id))
            ).scalar_one()
            await lock_budget(db, clinic_id, budget_item.budget_id)

            if new_quantity > item.quantity:
                # Same signed-quantity convention as `resync_invoiced_
                # quantities` (credit notes subtract, deleted invoices
                # excluded) — excluding THIS row so the edit is checked
                # against every OTHER sibling line on the same budget
                # item, not a stale invoiced_quantity cache.
                signed_qty = case(
                    (Invoice.credit_note_for_id.is_not(None), -InvoiceItem.quantity),
                    else_=InvoiceItem.quantity,
                )
                sibling_invoiced = await db.scalar(
                    select(func.coalesce(func.sum(signed_qty), 0))
                    .join(Invoice, Invoice.id == InvoiceItem.invoice_id)
                    .where(
                        InvoiceItem.budget_item_id == item.budget_item_id,
                        InvoiceItem.id != item.id,
                        Invoice.deleted_at.is_(None),
                    )
                )
                available = budget_item.quantity - max(0, sibling_invoiced)
                if new_quantity > available:
                    raise ValueError(
                        f"Requested quantity ({new_quantity}) exceeds available "
                        f"({available}) on budget item {budget_item.id}"
                    )

            if "discount_value" not in data and "discount_type" not in data:
                discount_type, discount_value = await _budget_linked_discount_for_quantity(
                    db, clinic_id, budget_item, new_quantity
                )
                item.discount_type = discount_type
                item.discount_value = discount_value

        if "description" in data and data["description"] is not None:
            item.description = data["description"]
        if "unit_price" in data and data["unit_price"] is not None:
            item.unit_price = Decimal(str(data["unit_price"]))
        if "quantity" in data and data["quantity"] is not None:
            item.quantity = data["quantity"]
        if "discount_type" in data:
            item.discount_type = data["discount_type"]
        if "discount_value" in data:
            item.discount_value = (
                Decimal(str(data["discount_value"])) if data["discount_value"] else None
            )
        if "vat_type_id" in data:
            # Update VAT rate
            if data["vat_type_id"]:
                vat_rate, legal_note = await _clinic_vat_type_fields(
                    db, clinic_id, data["vat_type_id"]
                )
                item.vat_rate = vat_rate
                # FIN-10: auto-fill from the new VAT type's own legal_note
                # unless this same request also sets vat_exempt_reason
                # explicitly (checked below, exclude_unset convention).
                if "vat_exempt_reason" not in data:
                    item.vat_exempt_reason = legal_note
            else:
                item.vat_rate = Decimal("0")
            item.vat_type_id = data["vat_type_id"]
        if "vat_exempt_reason" in data:
            item.vat_exempt_reason = data["vat_exempt_reason"]
        if "display_order" in data and data["display_order"] is not None:
            item.display_order = data["display_order"]

        if price_affecting:
            # Recalculate line totals
            taxation_enabled = await taxation_enabled_for_clinic(db, clinic_id)
            await InvoiceService.calculate_item_totals(item, taxation_enabled=taxation_enabled)

        await db.flush()

        if price_affecting:
            # Recalculate invoice totals
            await InvoiceService.recalculate_totals(db, invoice)
        await resync_invoiced_quantities(db, clinic_id, [item.budget_item_id])

        return item

    @staticmethod
    async def delete_item(
        db: AsyncSession,
        item: InvoiceItem,
        invoice: Invoice,
    ) -> None:
        """Delete an invoice item."""
        budget_item_id = item.budget_item_id
        for hook in BillingHookRegistry.get_all().values():
            await hook.on_draft_item_deleted(item, db)
        await db.delete(item)
        await db.flush()

        # Recalculate invoice totals
        await InvoiceService.recalculate_totals(db, invoice)
        await resync_invoiced_quantities(db, invoice.clinic_id, [budget_item_id])


class PatientReceivableService:
    """The authoritative patient receivable (financial architecture program
    F4 — FIN-01's invoice-aware half, FIN-15).

    Lives in billing, not payments, because the correct figure needs
    invoice-linkage awareness (an issued invoice's own open balance;
    whether a draft invoice's manual line has ever been linked to an
    earned entry) *alongside* earned entries — payments must never
    import billing (ADR 0010), so this is the legal direction; billing
    already depends on payments and already imports ``PatientEarnedEntry``
    for DIR-01's own ``list_uninvoiced_earned_entries``.

    §2's bucket split, implemented exactly:

    - **Invoiced** bucket: Σ open balance (``compute_paid_summaries_
      for_invoices``'s own ``balance_due`` — total minus payments minus
      proportional refunds) of every **issued** invoice for this patient.
      Credit notes are deliberately excluded here — netting an issued
      credit note into receivable needs its own settlement bookkeeping
      (FIN-06, F5), not yet built; counting its raw total as debt here
      would be wrong, not merely incomplete.
    - **Uninvoiced** bucket: Σ gross of every uninvoiced earned entry
      (``InvoiceItemService.list_uninvoiced_earned_entries`` — already
      patient-scoped, never a clinic-wide aggregate, same gotcha as that
      method) *plus* Σ gross of every **draft** invoice's non-budget
      lines (``budget_item_id IS NULL`` — a budget-linked draft line's
      debt is tracked via its budget, out of this method's scope; this
      includes both a manual line with no lineage at all, the FIN-15
      case, and a line already linked to an earned entry via
      ``InvoiceItem.earned_entry_id``). GitHub #78 (DF-77): that second
      shape used to be excluded here on the assumption it was still
      covered by the "uninvoiced earned entry" bucket above — but
      ``list_uninvoiced_earned_entries`` excludes any entry referenced
      by *any* invoice item, draft included, the instant
      ``create_from_earned_entry`` links it. Left unincluded here, the
      charge vanished from the patient's receivable the moment it was
      linked to a draft, only to reappear once the invoice was issued
      (at which point it is picked up by the invoiced bucket instead,
      not double-counted). A draft invoice's underlying charge must
      never disappear from the patient's balance just because it hasn't
      been issued yet.

    Both are **tax-inclusive** — uninvoiced earned entries use each
    entry's own frozen ``vat_rate`` (zeroed when the org's
    ``taxation_enabled`` flag is off, exactly as ``InvoiceService
    .calculate_item_totals`` already treats a fresh line); draft manual
    lines already store a tax-inclusive ``line_total`` directly.

    ``net_due`` is receivable minus the patient's available unrestricted
    credit (on-account balance not yet reserved/reassigned) — the
    "amount to actually collect right now" a reception screen needs,
    never the two raw numbers left for staff to subtract mentally.
    """

    @staticmethod
    async def get_patient_receivable(db: AsyncSession, clinic_id: UUID, patient_id: UUID) -> dict:
        from app.modules.payments.models import PaymentAllocation

        issued_invoice_ids_result = await db.execute(
            select(Invoice.id).where(
                Invoice.clinic_id == clinic_id,
                Invoice.patient_id == patient_id,
                Invoice.status.in_(["issued", "partial", "paid"]),
                Invoice.credit_note_for_id.is_(None),
            )
        )
        issued_invoice_ids = [row[0] for row in issued_invoice_ids_result.all()]
        paid_summaries = await compute_paid_summaries_for_invoices(
            db, clinic_id, issued_invoice_ids
        )
        invoiced_open_balance = sum(
            (balance_due for _, balance_due in paid_summaries.values()), Decimal("0")
        )

        taxation_enabled = await taxation_enabled_for_clinic(db, clinic_id)
        uninvoiced_entries = await InvoiceItemService.list_uninvoiced_earned_entries(
            db, clinic_id, patient_id
        )
        uninvoiced_earned_gross = Decimal("0")
        for entry in uninvoiced_entries:
            rate = (
                entry.vat_rate
                if (taxation_enabled and entry.vat_rate is not None)
                else Decimal("0")
            )
            uninvoiced_earned_gross += entry.amount + (entry.amount * rate / Decimal("100"))

        # GitHub #169: a soft-deleted draft keeps status="draft"
        # (delete_invoice only sets deleted_at) - without excluding it
        # here too, a deleted draft's manual/direct-treatment line kept
        # counting toward receivables forever.
        draft_manual_total_row = await db.execute(
            select(func.coalesce(func.sum(InvoiceItem.line_total), Decimal("0")))
            .join(Invoice, Invoice.id == InvoiceItem.invoice_id)
            .where(
                Invoice.clinic_id == clinic_id,
                Invoice.patient_id == patient_id,
                Invoice.status == "draft",
                Invoice.deleted_at.is_(None),
                InvoiceItem.budget_item_id.is_(None),
            )
        )
        draft_manual_gross: Decimal = draft_manual_total_row.scalar_one()

        uninvoiced_total = uninvoiced_earned_gross + draft_manual_gross
        receivable = invoiced_open_balance + uninvoiced_total

        from app.modules.payments.service import PaymentReadService

        # FIN-05: a manual (budget-free) invoice's "pay now" action
        # (``apply_payment_to_invoice``) deliberately allocates the
        # payment ``on_account`` *and* links it to that one invoice via
        # an explicit ``InvoicePayment`` row (issue #178 — payments has
        # no native "allocated to a specific billing invoice" target,
        # since that would need an FK into billing from payments,
        # forbidden by ADR 0010). Left alone, that money is double-
        # booked: counted as reducing the invoice's own open balance
        # above *and* as still-unassigned credit here. Net out whatever
        # of the on_account total has actually been spent on a specific
        # invoice via ``InvoicePayment`` — payments' own ledger cannot
        # make this correction itself (it cannot see billing's
        # ``InvoicePayment` table), which is exactly why this
        # correction belongs in this receivable summary, not there.
        #
        # GitHub #74 (DF-73): a fully- or partially-refunded on-account
        # payment kept contributing its original, pre-refund amount to
        # available credit forever — ``PaymentAllocation.amount`` alone
        # has no refund awareness. Both the raw total and its reserved
        # subset (below) now go through ``PaymentReadService
        # .refund_adjusted_on_account_total``, the same proportional
        # "imputed minus its share of the payment's refunds" idiom
        # ``compute_paid_summary`` already uses on the invoice side.
        on_account_total = await PaymentReadService.refund_adjusted_on_account_total(
            db, clinic_id, patient_id
        )

        # GitHub #75 (DF-74): this used to sum *every* ``InvoicePayment``
        # row for any payment that had an on-account allocation at all —
        # but a single payment can be split (e.g. part to a budget, part
        # on-account); the budget-linked share's own ``InvoicePayment``
        # rows (created by ``payment_bridge.reconcile_payment``, which
        # only ever targets budget-linked invoices) have nothing to do
        # with the on-account slice and were wrongly subtracted from it,
        # understating available credit. ``payment_bridge`` never writes
        # an ``InvoicePayment`` for a manual invoice (``budget_id IS
        # NULL``) — the only write path there is the explicit on-account
        # link this FIN-05 correction exists to net out — so scoping to
        # manual invoices makes this exact, not an approximation.
        invoice_linked_rows = await db.execute(
            select(InvoicePayment.payment_id, func.sum(InvoicePayment.amount))
            .join(Invoice, Invoice.id == InvoicePayment.invoice_id)
            .where(
                InvoicePayment.clinic_id == clinic_id,
                Invoice.budget_id.is_(None),
                InvoicePayment.payment_id.in_(
                    select(PaymentAllocation.payment_id)
                    .join(PaymentModel, PaymentModel.id == PaymentAllocation.payment_id)
                    .where(
                        PaymentModel.clinic_id == clinic_id,
                        PaymentModel.patient_id == patient_id,
                        PaymentAllocation.target_type == "on_account",
                    )
                ),
            )
            .group_by(InvoicePayment.payment_id)
        )
        linked_per_payment: dict[UUID, Decimal] = dict(invoice_linked_rows.all())

        # GitHub #74, continued: this correction must stay in step with
        # on_account_total's own refund-awareness above — both draw
        # from the same payment, so both must apply the identical
        # proportional refund-netting ratio `compute_paid_summary`
        # already uses, or the two halves of the FIN-05 cancellation
        # stop lining up. Left raw, a refunded manual-invoice payment
        # under-subtracted on_account_total (correctly) but still
        # over-subtracted this gross, unrefunded InvoicePayment total —
        # double-penalizing available_credit by the refunded amount.
        invoice_linked_from_on_account = Decimal("0")
        if linked_per_payment:
            linked_payment_ids = list(linked_per_payment.keys())
            full_amounts = dict(
                (
                    await db.execute(
                        select(PaymentModel.id, PaymentModel.amount).where(
                            PaymentModel.id.in_(linked_payment_ids)
                        )
                    )
                ).all()
            )
            refunded_amounts = dict(
                (
                    await db.execute(
                        select(
                            RefundModel.payment_id,
                            func.coalesce(func.sum(RefundModel.amount), Decimal("0")),
                        )
                        .where(RefundModel.payment_id.in_(linked_payment_ids))
                        .group_by(RefundModel.payment_id)
                    )
                ).all()
            )
            for pid, imputed in linked_per_payment.items():
                full_amount = full_amounts.get(pid, imputed)
                refunded = refunded_amounts.get(pid, Decimal("0"))
                adjustment = refunded * (imputed / full_amount) if full_amount > 0 else Decimal("0")
                invoice_linked_from_on_account += imputed - adjustment

        # SET-01 (financial architecture program F4): money reserved for a
        # specific future budget is excluded from Available Unrestricted
        # Credit — it is shown separately (reserved_advance) and only ever
        # applies to its named budget, released automatically (as a plain
        # budget allocation) the moment that budget is actually billed
        # (payment_bridge.sweep_budget_into_invoice). Netting it out here
        # mirrors FIN-05's already-established pattern of correcting
        # on_account_total for money that, while nominally on_account, is
        # not actually free/unassigned. GitHub #74: refund-adjusted the
        # same way as on_account_total above, so a refunded reservation
        # doesn't keep subtracting its original, pre-refund amount.
        reserved_advance = await PaymentReadService.refund_adjusted_on_account_total(
            db, clinic_id, patient_id, reserved_only=True
        )

        # FIN-06 (financial architecture program F5): a credit note's
        # 'credit' settlement portions add to Available Unrestricted
        # Credit directly — never via a synthetic Payment row, which
        # would contaminate every collections/revenue report that sums
        # Payment/PaymentAllocation amounts (no money was actually
        # collected). Not yet decrementable by a future "spend it"
        # action — that's 'reapplication', explicitly not built this
        # pass (see settlement.py's module docstring).
        credit_note_credit_row = await db.execute(
            select(func.coalesce(func.sum(CreditNoteSettlementPortion.amount), Decimal("0")))
            .join(Invoice, Invoice.id == CreditNoteSettlementPortion.credit_note_id)
            .where(
                Invoice.clinic_id == clinic_id,
                Invoice.patient_id == patient_id,
                CreditNoteSettlementPortion.settlement_type == "credit",
            )
        )
        credit_note_credit: Decimal = credit_note_credit_row.scalar_one()

        available_credit = max(
            Decimal("0"),
            on_account_total
            - invoice_linked_from_on_account
            - reserved_advance
            + credit_note_credit,
        )

        # §2's fourth number: money the clinic owes the patient via a
        # credit-note settlement not yet executed (opposite sign from
        # Receivable; never merged into either Receivable or Credit).
        pending_refund_row = await db.execute(
            select(func.coalesce(func.sum(CreditNoteSettlementPortion.amount), Decimal("0")))
            .join(Invoice, Invoice.id == CreditNoteSettlementPortion.credit_note_id)
            .where(
                Invoice.clinic_id == clinic_id,
                Invoice.patient_id == patient_id,
                CreditNoteSettlementPortion.settlement_type == "pending",
                CreditNoteSettlementPortion.status == "pending",
            )
        )
        pending_refund_obligation: Decimal = pending_refund_row.scalar_one()

        return {
            "patient_id": patient_id,
            "invoiced_open_balance": invoiced_open_balance,
            "uninvoiced_gross": uninvoiced_total,
            "receivable": receivable,
            "available_credit": available_credit,
            "reserved_advance": reserved_advance,
            "pending_refund_obligation": pending_refund_obligation,
            "net_due": max(Decimal("0"), receivable - available_credit),
            "credit_surplus": max(Decimal("0"), available_credit - receivable),
        }


class InvoiceService:
    """Service for invoice operations."""

    @staticmethod
    async def calculate_item_totals(item: InvoiceItem, *, taxation_enabled: bool = True) -> None:
        """Calculate line totals for an item.

        ``taxation_enabled=False`` (§10): the rate used for ``line_tax``
        is forced to 0 for this calculation only — ``item.vat_rate``
        itself (the stored classification) is never touched here.

        GitHub #166 (QA04-DISC-01): a percentage discount above 100% was
        never rejected — ``create_item``/``update_item`` both mutate the
        item's own ``discount_type``/``discount_value`` onto the already-
        loaded row *before* calling this, so by the time this runs they
        already reflect the final merged state regardless of whether a
        partial update touched one field or both, making this the single
        correct choke point for the check (not the Create/Update schemas,
        which only ever see one request's own fields). A percentage must
        be rejected outright past 100, never silently clamped, since
        clamping would silently charge a different discount than the one
        actually requested.

        GitHub #172: an absolute discount is stored as a positive
        magnitude regardless of the line's own sign — a credit-note line
        negates ``unit_price`` (so ``line_subtotal`` is negative) but
        keeps ``discount_value`` positive. The naive ``min(discount_value,
        line_subtotal)`` cap then collapses onto the (negative) subtotal
        itself, zeroing the credit instead of reversing it. Capping the
        discount's *magnitude* at ``abs(line_subtotal)`` and giving it the
        same sign as the subtotal keeps a positive line's behaviour
        unchanged while making a negative (credit-note) line reverse
        correctly.
        """
        # Line subtotal = unit_price * quantity
        item.line_subtotal = item.unit_price * item.quantity

        # Calculate discount
        item.line_discount = Decimal("0.00")
        if item.discount_type and item.discount_value:
            if item.discount_type == "percentage":
                if not (Decimal("0") <= item.discount_value <= Decimal("100")):
                    raise ValueError(
                        "A percentage discount must be between 0 and 100; got "
                        f"{item.discount_value}"
                    )
                item.line_discount = item.line_subtotal * item.discount_value / Decimal("100")
            else:  # absolute
                magnitude = min(item.discount_value, abs(item.line_subtotal))
                item.line_discount = -magnitude if item.line_subtotal < 0 else magnitude

        # Subtotal after discount
        taxable_amount = item.line_subtotal - item.line_discount

        # Calculate tax
        effective_rate = item.vat_rate if taxation_enabled else Decimal("0")
        item.line_tax = taxable_amount * Decimal(str(effective_rate)) / Decimal("100")

        # Line total
        item.line_total = taxable_amount + item.line_tax

    @staticmethod
    async def recalculate_totals(db: AsyncSession, invoice: Invoice) -> None:
        """Recalculate invoice totals from items."""
        # Reload items to ensure fresh data
        await db.refresh(invoice, ["items"])

        subtotal = Decimal("0.00")
        total_discount = Decimal("0.00")
        total_tax = Decimal("0.00")
        total = Decimal("0.00")

        for item in invoice.items:
            subtotal += item.line_subtotal
            total_discount += item.line_discount
            total_tax += item.line_tax
            total += item.line_total

        invoice.subtotal = subtotal
        invoice.total_discount = total_discount
        invoice.total_tax = total_tax
        invoice.total = total

        await db.flush()

    @staticmethod
    async def list_invoices(
        db: AsyncSession,
        clinic_id: UUID,
        page: int = 1,
        page_size: int = 20,
        patient_id: UUID | None = None,
        status: list[str] | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        due_from: date | None = None,
        due_to: date | None = None,
        overdue: bool | None = None,
        search: str | None = None,
        budget_id: UUID | None = None,
        is_credit_note: bool | None = None,
        compliance_severity: list[str] | None = None,
        *,
        sort: str | None = None,
    ) -> tuple[list[Invoice], int]:
        """List invoices with filtering and pagination."""
        conditions = [
            Invoice.clinic_id == clinic_id,
            Invoice.deleted_at.is_(None),
        ]

        if patient_id:
            conditions.append(Invoice.patient_id == patient_id)

        if status:
            conditions.append(Invoice.status.in_(status))

        if date_from:
            conditions.append(Invoice.issue_date >= date_from)

        if date_to:
            conditions.append(Invoice.issue_date <= date_to)

        if due_from:
            conditions.append(Invoice.due_date >= due_from)

        if due_to:
            conditions.append(Invoice.due_date <= due_to)

        if overdue:
            today = await clinic_today_for(db, clinic_id)
            conditions.append(
                and_(
                    Invoice.due_date < today,
                    Invoice.status.in_(["issued", "partial"]),
                )
            )

        if budget_id:
            conditions.append(Invoice.budget_id == budget_id)

        if is_credit_note is not None:
            if is_credit_note:
                conditions.append(Invoice.credit_note_for_id.isnot(None))
            else:
                conditions.append(Invoice.credit_note_for_id.is_(None))

        if compliance_severity:
            # Country-agnostic: matches any country key in the JSONB
            # whose ``severity`` is in the requested list. Compliance
            # modules (verifactu et al.) write ``severity`` themselves
            # — billing knows nothing about the vocabulary beyond the
            # whitelist enforced at the router boundary.
            from sqlalchemy import bindparam, text

            jsonpath = (
                "$.* ? (" + " || ".join([f'@.severity == "{s}"' for s in compliance_severity]) + ")"
            )
            # Whitelist guarantees only [a-z] values, so the inline
            # interpolation above is safe — but assert defensively.
            assert all(s.isalpha() and s.islower() for s in compliance_severity)
            # CAST a jsonpath: asyncpg envía el bindparam como VARCHAR
            # y PostgreSQL no acepta VARCHAR para el segundo argumento.
            conditions.append(
                text(
                    "jsonb_path_exists(invoices.compliance_data, CAST(:jp AS jsonpath))"
                ).bindparams(bindparam("jp", value=jsonpath))
            )

        # The search filter joins ``patients`` to match by patient name —
        # so both the count and the data query share the same join when
        # active. Without search we count the indexed invoices table
        # directly, no join overhead.
        search_join_needed = False
        if search:
            from app.modules.patients.models import Patient

            search_term = f"%{search}%"
            conditions.append(
                or_(
                    Invoice.invoice_number.ilike(search_term),
                    Patient.first_name.ilike(search_term),
                    Patient.last_name.ilike(search_term),
                )
            )
            search_join_needed = True

        count_stmt = select(func.count(Invoice.id))
        if search_join_needed:
            from app.modules.patients.models import Patient

            count_stmt = count_stmt.select_from(Invoice).outerjoin(Patient)
        total = (await db.execute(count_stmt.where(*conditions))).scalar() or 0

        query = (
            select(Invoice)
            .where(*conditions)
            .options(
                joinedload(Invoice.patient),
                joinedload(Invoice.creator),
            )
            .order_by(parse_sort(sort, _INVOICE_SORT_ALLOW, _INVOICE_SORT_DEFAULT), Invoice.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        if search_join_needed:
            from app.modules.patients.models import Patient

            query = query.outerjoin(Patient)

        result = await db.execute(query)
        invoices = list(result.scalars().unique().all())

        return invoices, total

    @staticmethod
    async def list_for_export(
        db: AsyncSession,
        clinic_id: UUID,
        date_from: date | None = None,
        date_to: date | None = None,
        statuses: list[str] | None = None,
        period_basis: Literal["invoice", "transaction"] = "invoice",
    ) -> list[Invoice]:
        """Fetch issued invoices for accountant export, items + allocated
        payments eager-loaded.

        Not paginated — an accounting period (month/quarter/year) is
        bounded and fits in memory. Drafts are always excluded (they are
        not fiscal documents). When ``statuses`` is given it further
        narrows the set; otherwise all non-draft invoices are returned.

        GitHub #199: ``period_basis="invoice"`` (default, unchanged) is
        an invoice-issuance cohort — "every invoice issued in this
        window," regardless of when it was paid or refunded. A January
        invoice paid in February and refunded in March only ever shows
        up when January is queried; querying February or March omits
        those cash events entirely, which can silently reopen a
        previously closed accounting period.
        ``period_basis="transaction"`` instead widens the invoice set to
        "every invoice with a payment or refund whose own date falls in
        this window," regardless of issue date — a real cash-period
        report. This is deliberately a coarse, UTC-based *prefilter*
        (widened by a day on each side): the exact clinic-local day
        match that decides which individual payment/refund *rows* this
        export's ``payment_rows`` go on to include happens there, where
        ``clinic_zone_for`` is already used for exactly this reason
        (GitHub #164). Narrowing this prefilter to the clinic-exact
        window would risk excluding an invoice entirely, instead of
        just excluding the one row that's actually out of range.
        """
        conditions = [
            Invoice.clinic_id == clinic_id,
            Invoice.deleted_at.is_(None),
            Invoice.status != "draft",
        ]
        if statuses:
            conditions.append(Invoice.status.in_(statuses))

        if period_basis == "transaction":
            if date_from or date_to:
                payment_conditions = [PaymentModel.clinic_id == clinic_id]
                refund_conditions = [PaymentModel.clinic_id == clinic_id]
                if date_from:
                    wide_from = date_from - timedelta(days=1)
                    payment_conditions.append(PaymentModel.payment_date >= wide_from)
                    refund_conditions.append(
                        RefundModel.refunded_at >= datetime.combine(wide_from, time.min, tzinfo=UTC)
                    )
                if date_to:
                    wide_to = date_to + timedelta(days=1)
                    payment_conditions.append(PaymentModel.payment_date <= wide_to)
                    refund_conditions.append(
                        RefundModel.refunded_at <= datetime.combine(wide_to, time.max, tzinfo=UTC)
                    )
                matching_invoice_ids = (
                    select(InvoicePayment.invoice_id)
                    .join(PaymentModel, PaymentModel.id == InvoicePayment.payment_id)
                    .where(*payment_conditions)
                    .union(
                        select(InvoicePayment.invoice_id)
                        .join(PaymentModel, PaymentModel.id == InvoicePayment.payment_id)
                        .join(RefundModel, RefundModel.payment_id == PaymentModel.id)
                        .where(*refund_conditions)
                    )
                )
                conditions.append(Invoice.id.in_(matching_invoice_ids))
        else:
            if date_from:
                conditions.append(Invoice.issue_date >= date_from)
            if date_to:
                conditions.append(Invoice.issue_date <= date_to)

        query = (
            select(Invoice)
            .where(*conditions)
            .options(
                joinedload(Invoice.patient),
                joinedload(Invoice.series),
                selectinload(Invoice.items),
                selectinload(Invoice.invoice_payments)
                .joinedload(InvoicePayment.payment)
                .selectinload(PaymentModel.refunds),
            )
            .order_by(Invoice.issue_date, Invoice.invoice_number)
        )
        result = await db.execute(query)
        return list(result.scalars().unique().all())

    @staticmethod
    async def list_all_invoice_payment_links_for_payments(
        db: AsyncSession, clinic_id: UUID, payment_ids: list[UUID]
    ) -> list[tuple[UUID, UUID, Decimal]]:
        """GitHub #103 (DF-102): every ``(payment_id, invoice_payment_id,
        amount)`` tuple for these payments — across *every* invoice of
        this clinic, not just the ones a particular export's date/status
        filter happens to include.

        The accounting export's refund-share allocation needs this full
        set, unfiltered, so a given invoice's own allocated share of a
        split refund stays the same no matter which *other* invoices an
        export run's filters happen to include or exclude — allocate
        first across the complete set of links, then let the caller
        apply its own filter to which rows it actually prints.
        """
        if not payment_ids:
            return []
        rows = await db.execute(
            select(InvoicePayment.payment_id, InvoicePayment.id, InvoicePayment.amount).where(
                InvoicePayment.clinic_id == clinic_id,
                InvoicePayment.payment_id.in_(payment_ids),
            )
        )
        return [(row[0], row[1], row[2]) for row in rows.all()]

    @staticmethod
    async def get_invoice(
        db: AsyncSession,
        clinic_id: UUID,
        invoice_id: UUID,
        include_items: bool = True,
        include_payments: bool = True,
    ) -> Invoice | None:
        """Get an invoice by ID with optional related data."""
        query = select(Invoice).where(
            Invoice.id == invoice_id,
            Invoice.clinic_id == clinic_id,
            Invoice.deleted_at.is_(None),
        )

        options = [
            joinedload(Invoice.patient),
            joinedload(Invoice.creator),
            joinedload(Invoice.issuer),
            joinedload(Invoice.budget),
            joinedload(Invoice.credit_note_for),
            joinedload(Invoice.series),
        ]

        if include_items:
            options.append(selectinload(Invoice.items).joinedload(InvoiceItem.catalog_item))
            options.append(selectinload(Invoice.items).joinedload(InvoiceItem.vat_type))

        if include_payments:
            options.append(
                selectinload(Invoice.invoice_payments).joinedload(InvoicePayment.payment)
            )

        query = query.options(*options)

        result = await db.execute(query)
        return result.scalar_one_or_none()

    @staticmethod
    async def create_invoice(
        db: AsyncSession,
        clinic_id: UUID,
        created_by: UUID,
        patient_id: UUID,
        series_id: UUID | None = None,
        payment_term_days: int = 30,
        due_date: date | None = None,
        notes: dict | None = None,
    ) -> Invoice:
        """Create a new invoice as a draft.

        Invoice number is NOT assigned here - it will be assigned when the
        invoice is issued via InvoiceWorkflowService.issue_invoice().
        This prevents gaps in numbering when drafts are cancelled.

        Billing data is NOT stored for drafts - it comes dynamically from the
        patient. When the invoice is issued, billing data is snapshotted.
        """
        # Verify patient exists
        from app.modules.patients.models import Patient

        result = await db.execute(
            select(Patient).where(
                Patient.id == patient_id,
                Patient.clinic_id == clinic_id,
            )
        )
        patient = result.scalar_one_or_none()
        if not patient:
            raise ValueError("Patient not found")
        if series_id is not None:
            # Another clinic's series was stored and only failed at issue
            # ("Series not found"); an unknown id was a 500 (FK).
            series = await db.scalar(
                select(InvoiceSeries.id).where(
                    InvoiceSeries.id == series_id, InvoiceSeries.clinic_id == clinic_id
                )
            )
            if series is None:
                raise ValueError("Invoice series not found")

        # Draft invoices don't store billing data - it comes from patient dynamically
        invoice = Invoice(
            clinic_id=clinic_id,
            patient_id=patient_id,
            invoice_number=None,  # Assigned when issued
            series_id=series_id,  # Can be pre-selected, but number generated on issue
            sequential_number=None,  # Assigned when issued
            status="draft",
            payment_term_days=payment_term_days,
            due_date=due_date,
            billing_name=None,  # Comes from patient for drafts
            billing_tax_id=None,
            billing_address=None,
            billing_email=None,
            internal_notes=notes.get("internal_notes") if notes else None,
            public_notes=notes.get("public_notes") if notes else None,
            created_by=created_by,
        )
        db.add(invoice)
        await db.flush()

        # Add history
        await InvoiceHistoryService.add_entry(
            db,
            clinic_id=clinic_id,
            invoice_id=invoice.id,
            action="created",
            changed_by=created_by,
            new_state={"status": "draft"},
        )

        return invoice

    @staticmethod
    async def update_invoice(
        db: AsyncSession,
        invoice: Invoice,
        updated_by: UUID,
        data: dict,
    ) -> Invoice:
        """Update an invoice (only drafts).

        For drafts, billing data is not stored - it comes from the patient.
        Patient can be changed for draft invoices.
        """
        from .workflow import InvoiceWorkflowService

        if not InvoiceWorkflowService.can_edit(invoice):
            raise ValueError("Can only edit draft invoices")

        previous_state = {}

        # Handle patient change (only for drafts without budget link)
        if "patient_id" in data and data["patient_id"]:
            new_patient_id = data["patient_id"]
            if new_patient_id != invoice.patient_id:
                # Can't change patient if linked to a budget
                if invoice.budget_id:
                    raise ValueError("Cannot change patient for invoice linked to a budget")

                # GitHub #79 (DF-78): same invariant as the budget guard
                # just above, for a direct-treatment line — reassigning
                # the invoice's patient would leave an
                # `InvoiceItem.earned_entry_id` pointing at a
                # `PatientEarnedEntry` for the OLD patient while the
                # invoice itself now bills the new one.
                has_earned_link = (
                    await db.execute(
                        select(InvoiceItem.id)
                        .where(
                            InvoiceItem.invoice_id == invoice.id,
                            InvoiceItem.earned_entry_id.is_not(None),
                        )
                        .limit(1)
                    )
                ).first()
                if has_earned_link is not None:
                    raise ValueError(
                        "Cannot change patient for invoice linked to a direct treatment entry"
                    )

                # Verify new patient exists
                from app.modules.patients.models import Patient

                result = await db.execute(
                    select(Patient).where(
                        Patient.id == new_patient_id,
                        Patient.clinic_id == invoice.clinic_id,
                    )
                )
                new_patient = result.scalar_one_or_none()
                if not new_patient:
                    raise ValueError("Patient not found")

                previous_state["patient_id"] = str(invoice.patient_id)
                invoice.patient_id = new_patient_id

        if "payment_term_days" in data and data["payment_term_days"] is not None:
            previous_state["payment_term_days"] = invoice.payment_term_days
            invoice.payment_term_days = data["payment_term_days"]

        if "due_date" in data:
            previous_state["due_date"] = invoice.due_date.isoformat() if invoice.due_date else None
            invoice.due_date = data["due_date"]

        if "internal_notes" in data:
            previous_state["internal_notes"] = invoice.internal_notes
            invoice.internal_notes = data["internal_notes"]

        if "public_notes" in data:
            previous_state["public_notes"] = invoice.public_notes
            invoice.public_notes = data["public_notes"]

        await db.flush()

        # Add history
        if previous_state:
            await InvoiceHistoryService.add_entry(
                db,
                clinic_id=invoice.clinic_id,
                invoice_id=invoice.id,
                action="updated",
                changed_by=updated_by,
                previous_state=previous_state,
                new_state={k: str(getattr(invoice, k)) for k in previous_state.keys()},
            )

        return invoice

    @staticmethod
    async def delete_invoice(
        db: AsyncSession,
        invoice: Invoice,
        deleted_by: UUID,
    ) -> None:
        """Soft delete an invoice (only drafts)."""
        from .workflow import InvoiceWorkflowService

        if not InvoiceWorkflowService.can_edit(invoice):
            raise ValueError("Can only delete draft invoices")

        invoice.deleted_at = datetime.now(UTC)

        await InvoiceHistoryService.add_entry(
            db,
            clinic_id=invoice.clinic_id,
            invoice_id=invoice.id,
            action="deleted",
            changed_by=deleted_by,
        )

        await db.flush()
        await resync_invoiced_quantities_for_invoice(db, invoice)

    @staticmethod
    async def create_from_budget(
        db: AsyncSession,
        clinic_id: UUID,
        created_by: UUID,
        budget_id: UUID,
        items: list[dict],
        payment_term_days: int | None = None,
        due_date: date | None = None,
        notes: dict | None = None,
    ) -> Invoice:
        """Create an invoice from a budget with partial invoicing support.

        Args:
            db: Database session
            clinic_id: Clinic ID
            created_by: User creating the invoice
            budget_id: Budget to invoice from
            items: List of items to invoice:
                   [{"budget_item_id": UUID, "quantity": int | None}, ...]
            payment_term_days: Optional payment term override
            due_date: Optional due date
            notes: Optional notes

        Returns:
            Created invoice (draft, billing data from patient)
        """
        from app.modules.budget.models import Budget, BudgetItem
        from app.modules.budget.pricing import (
            EffectiveRateView,
            allocate_global_discount,
            effective_rate_from_line_tax,
        )

        from .payment_bridge import lock_budget

        # Serialize concurrent wizards on the same quote (available-qty check below).
        await lock_budget(db, clinic_id, budget_id)

        # Get budget
        result = await db.execute(
            select(Budget)
            .where(
                Budget.id == budget_id,
                Budget.clinic_id == clinic_id,
                Budget.deleted_at.is_(None),
            )
            .options(selectinload(Budget.items).joinedload(BudgetItem.catalog_item))
        )
        budget = result.scalar_one_or_none()

        if not budget:
            raise ValueError("Budget not found")

        # Validate budget status (must be accepted or completed)
        if budget.status not in ["accepted", "completed"]:
            raise ValueError(f"Cannot invoice budget with status '{budget.status}'")

        # Create invoice (billing data comes from patient dynamically for drafts)
        invoice = await InvoiceService.create_invoice(
            db,
            clinic_id=clinic_id,
            created_by=created_by,
            patient_id=budget.patient_id,
            payment_term_days=payment_term_days or 30,
            due_date=due_date,
            notes=notes,
        )

        # Link to budget
        invoice.budget_id = budget_id

        # Create invoice items from budget items. The quote's global
        # discount is prorated into each line (ex-tax) — Verifactu derives
        # BaseImponible per line, so an invoice-level discount is not an
        # option. Result: absolute when any global share or absolute line
        # discount is involved (prorated by invoiced quantity), percentage
        # kept only when it is the sole, quantity-independent discount.
        budget_items_map = {str(bi.id): bi for bi in budget.items}
        global_shares = dict(
            zip(
                (str(bi.id) for bi in budget.items),
                allocate_global_discount(
                    budget.global_discount_type,
                    budget.global_discount_value,
                    [EffectiveRateView(bi) for bi in budget.items],
                ),
                strict=True,
            )
        )

        # GitHub #170: a batch with the same budget_item_id repeated
        # across two rows would otherwise validate each row against the
        # SAME pre-loop `available_qty` independently, letting both pass
        # even though the budget item only has enough for one. Reject
        # the batch outright under the budget lock already taken above —
        # simpler and unambiguous than guessing how to split one
        # budget_item_id's capacity across duplicate rows.
        seen_budget_item_ids: set[str] = set()
        for item_spec in items:
            bid = str(item_spec["budget_item_id"])
            if bid in seen_budget_item_ids:
                raise ValueError(f"Budget item {bid} appears more than once in this request")
            seen_budget_item_ids.add(bid)

        # GitHub #178: cumulative absolute discount already assigned to
        # ACTIVE invoice lines for each budget item in this batch, so
        # the LAST partial invoice of a budget item can reconcile to the
        # exact remaining entitlement instead of re-deriving its own
        # independently-rounded share — three 1-unit invoices of a
        # 3-unit, 1.00-fixed-discount line must sum to exactly 1.00, not
        # 0.99 (0.33 x 3) or 1.02 (0.34 x 3).
        already_assigned_discount: dict[str, Decimal] = {}
        if seen_budget_item_ids:
            rows = await db.execute(
                select(InvoiceItem.budget_item_id, func.sum(InvoiceItem.discount_value))
                .join(Invoice, Invoice.id == InvoiceItem.invoice_id)
                .where(
                    InvoiceItem.budget_item_id.in_([UUID(bid) for bid in seen_budget_item_ids]),
                    InvoiceItem.discount_type == "absolute",
                    Invoice.deleted_at.is_(None),
                    Invoice.status.notin_(("voided", "cancelled")),
                    Invoice.credit_note_for_id.is_(None),
                )
                .group_by(InvoiceItem.budget_item_id)
            )
            already_assigned_discount = {str(row[0]): row[1] for row in rows.all()}

        for item_spec in items:
            budget_item_id = str(item_spec["budget_item_id"])
            budget_item = budget_items_map.get(budget_item_id)

            if not budget_item:
                raise ValueError(f"Budget item {budget_item_id} not found")

            # Calculate available quantity
            available_qty = budget_item.quantity - budget_item.invoiced_quantity

            if available_qty <= 0:
                raise ValueError(f"Budget item {budget_item_id} is fully invoiced")

            # Determine quantity to invoice
            requested_qty = item_spec.get("quantity")
            if requested_qty is None:
                quantity = available_qty
            else:
                if requested_qty > available_qty:
                    raise ValueError(
                        f"Requested quantity ({requested_qty}) exceeds available ({available_qty})"
                    )
                quantity = requested_qty

            # Get description from catalog item
            description = "Unknown treatment"
            internal_code = None
            if budget_item.catalog_item:
                names = budget_item.catalog_item.names or {}
                description = catalog_name(names) or description
                internal_code = budget_item.catalog_item.internal_code

            global_share = global_shares[budget_item_id]
            line_discount = Decimal(str(budget_item.line_discount or 0)) + global_share
            if global_share == 0 and budget_item.discount_type == "percentage":
                discount_type, discount_value = "percentage", budget_item.discount_value
            elif line_discount > 0:
                discount_type = "absolute"
                if quantity == available_qty:
                    # GitHub #178: this invoice consumes every remaining
                    # unit of the budget item — reconcile to the exact
                    # remainder of the entitlement rather than a fresh,
                    # independently-rounded ratio, so the sum across
                    # every partial invoice of this budget item is
                    # always exactly `line_discount`, never a cent off.
                    discount_value = line_discount - already_assigned_discount.get(
                        budget_item_id, Decimal("0")
                    )
                else:
                    ratio = Decimal(quantity) / Decimal(budget_item.quantity)
                    discount_value = (line_discount * ratio).quantize(Decimal("0.01"))
            else:
                discount_type, discount_value = None, None

            # Create invoice item
            invoice_item = InvoiceItem(
                clinic_id=clinic_id,
                invoice_id=invoice.id,
                budget_item_id=budget_item.id,
                catalog_item_id=budget_item.catalog_item_id,
                description=description,
                internal_code=internal_code,
                unit_price=budget_item.unit_price,
                quantity=quantity,
                discount_type=discount_type,
                discount_value=discount_value,
                vat_type_id=budget_item.vat_type_id,
                vat_rate=budget_item.vat_rate,
                # FIN-10: the budget item's own frozen snapshot, not a
                # live re-derivation from the catalog item at invoicing
                # time — see BudgetItem.vat_exempt_reason's docstring.
                vat_exempt_reason=budget_item.vat_exempt_reason,
                tooth_number=budget_item.tooth_number,
                surfaces=budget_item.surfaces,
                display_order=budget_item.display_order,
                # GitHub #50, DF-49 · B10: copy-through only, display
                # grouping/provenance — no change to any discount or
                # proration math above for a bundle member line.
                bundle_instance_id=budget_item.bundle_instance_id,
                bundle_id=budget_item.bundle_id,
                bundle_name_snapshot=budget_item.bundle_name_snapshot,
            )
            db.add(invoice_item)

            # Calculate line totals — reflecting exactly what the patient
            # agreed to pay on the accepted quote (§10), derived from the
            # budget item's own already-computed line_tax rather than
            # the organization's *current* taxation_enabled, which may
            # have changed since acceptance.
            budget_item_taxed = effective_rate_from_line_tax(budget_item) != 0
            await InvoiceService.calculate_item_totals(
                invoice_item, taxation_enabled=budget_item_taxed
            )

        await db.flush()

        # Recalculate invoice totals
        await InvoiceService.recalculate_totals(db, invoice)

        await db.flush()
        await resync_invoiced_quantities_for_invoice(db, invoice)

        return invoice


async def resync_invoiced_quantities(
    db: AsyncSession, clinic_id: UUID, budget_item_ids: Iterable[UUID | None]
) -> None:
    """Recompute ``BudgetItem.invoiced_quantity`` from the live invoice lines.

    The column is a derived cache, never incremented by hand (issue #175):
    a line counts while its document is not deleted/voided, and credit-note
    lines subtract. Idempotent — call after any mutation of an ``InvoiceItem``
    that carries a ``budget_item_id``.
    """
    from app.modules.budget.models import BudgetItem

    ids = {i for i in budget_item_ids if i is not None}
    if not ids:
        return

    signed_qty = case(
        (Invoice.credit_note_for_id.is_not(None), -InvoiceItem.quantity),
        else_=InvoiceItem.quantity,
    )
    rows = await db.execute(
        select(InvoiceItem.budget_item_id, func.sum(signed_qty))
        .join(Invoice, Invoice.id == InvoiceItem.invoice_id)
        .where(
            Invoice.clinic_id == clinic_id,
            Invoice.deleted_at.is_(None),
            InvoiceItem.budget_item_id.in_(ids),
        )
        .group_by(InvoiceItem.budget_item_id)
    )
    totals = dict(rows.all())

    items = await db.execute(
        select(BudgetItem).where(BudgetItem.id.in_(ids), BudgetItem.clinic_id == clinic_id)
    )
    for item in items.scalars():
        item.invoiced_quantity = max(0, totals.get(item.id, 0))
    await db.flush()


async def resync_invoiced_quantities_for_invoice(db: AsyncSession, invoice: Invoice) -> None:
    """``resync_invoiced_quantities`` for every budget line the invoice touches."""
    rows = await db.execute(
        select(InvoiceItem.budget_item_id).where(
            InvoiceItem.invoice_id == invoice.id, InvoiceItem.budget_item_id.is_not(None)
        )
    )
    await resync_invoiced_quantities(db, invoice.clinic_id, rows.scalars().all())


async def compute_paid_summaries_for_invoices(
    db: AsyncSession, clinic_id: UUID, invoice_ids: list[UUID]
) -> dict[UUID, tuple[Decimal, Decimal]]:
    """Batch version of ``compute_paid_summary`` for list views.

    Returns ``{invoice_id: (total_paid, balance_due)}``. Invoices with
    no ``InvoicePayment`` rows still appear with ``(0, invoice.total)``.
    """
    if not invoice_ids:
        return {}

    # Imputed amounts per (invoice, payment).
    imp_rows = await db.execute(
        select(
            InvoicePayment.invoice_id,
            InvoicePayment.payment_id,
            func.sum(InvoicePayment.amount),
        )
        .where(
            InvoicePayment.clinic_id == clinic_id,
            InvoicePayment.invoice_id.in_(invoice_ids),
        )
        .group_by(InvoicePayment.invoice_id, InvoicePayment.payment_id)
    )

    imputed_by_invoice: dict[UUID, dict[UUID, Decimal]] = {}
    payment_ids: set[UUID] = set()
    for invoice_id, payment_id, amount in imp_rows.all():
        imputed_by_invoice.setdefault(invoice_id, {})[payment_id] = amount
        payment_ids.add(payment_id)

    payment_amount: dict[UUID, Decimal] = {}
    refunded_per_payment: dict[UUID, Decimal] = {}
    if payment_ids:
        pay_rows = await db.execute(
            select(PaymentModel.id, PaymentModel.amount).where(PaymentModel.id.in_(payment_ids))
        )
        payment_amount = {row[0]: row[1] for row in pay_rows.all()}

        ref_rows = await db.execute(
            select(RefundModel.payment_id, func.sum(RefundModel.amount))
            .where(RefundModel.payment_id.in_(payment_ids))
            .group_by(RefundModel.payment_id)
        )
        refunded_per_payment = {row[0]: row[1] or Decimal("0") for row in ref_rows.all()}

    totals_rows = await db.execute(
        select(Invoice.id, Invoice.total).where(Invoice.id.in_(invoice_ids))
    )
    totals: dict[UUID, Decimal] = {row[0]: row[1] for row in totals_rows.all()}

    # FIN-06: see compute_paid_summary's own docstring.
    reductions = await _reduction_totals_for_invoices(db, clinic_id, invoice_ids)

    out: dict[UUID, tuple[Decimal, Decimal]] = {}
    for invoice_id in invoice_ids:
        net_paid = Decimal("0")
        for payment_id, imputed in imputed_by_invoice.get(invoice_id, {}).items():
            full = payment_amount.get(payment_id, imputed)
            refunded = refunded_per_payment.get(payment_id, Decimal("0"))
            adjustment = refunded * (imputed / full) if full > 0 else Decimal("0")
            net_paid += imputed - adjustment
        total = totals.get(invoice_id, Decimal("0"))
        reduction = reductions.get(invoice_id, Decimal("0"))
        out[invoice_id] = (net_paid, total - net_paid - reduction)
    return out


class InvoicePaymentService:
    """Operations on the ``invoice_payments`` link table."""

    @staticmethod
    async def list_for_invoice(
        db: AsyncSession, clinic_id: UUID, invoice_id: UUID
    ) -> list[InvoicePayment]:
        result = await db.execute(
            select(InvoicePayment)
            .where(
                InvoicePayment.clinic_id == clinic_id,
                InvoicePayment.invoice_id == invoice_id,
            )
            .options(
                joinedload(InvoicePayment.payment).options(
                    selectinload(PaymentModel.allocations),
                    selectinload(PaymentModel.refunds),
                    joinedload(PaymentModel.recorder),
                    joinedload(PaymentModel.patient),
                )
            )
            .order_by(desc(InvoicePayment.created_at))
        )
        return list(result.scalars().unique().all())
