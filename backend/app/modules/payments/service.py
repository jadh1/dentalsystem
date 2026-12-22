"""Read-side services for the payments module.

Write paths (create/refund/reallocate) live in ``workflow.py``. This
module hosts:
- ``PaymentService``      — list / get with eager loads
- ``PaymentReadService``  — narrow public surface other modules read
- ``LedgerService``       — patient ledger (KPIs + timeline)
- ``PaymentReportsService`` — clinic-wide reports
"""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Literal
from uuid import UUID

from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from app.core.auth.models import User
from app.core.i18n_names import catalog_name
from app.core.list_query import parse_sort
from app.core.utils.dates import clinic_today_for, clinic_zone_for
from app.core.utils.taxation import taxation_enabled_for_clinic
from app.modules.budget.models import Budget

from .models import (
    PatientEarnedEntry,
    Payment,
    PaymentAllocation,
    Refund,
)
from .schemas import (
    AgingBucket,
    AgingBuckets,
    BudgetSummaryByIds,
    LedgerEntry,
    MethodBreakdown,
    PatientLedger,
    PatientSummaryByIds,
    PaymentsSummary,
    PaymentsTrends,
    ProfessionalBreakdown,
    RefundsReport,
    TrendPoint,
)

# Public sort fields for /payments list. amount + date are the two real
# use cases; everything else is too noisy to be useful in a list.
_PAYMENT_SORT_ALLOW = {
    "payment_date": Payment.payment_date,
    "amount": Payment.amount,
    "created_at": Payment.created_at,
}
_PAYMENT_SORT_DEFAULT = "payment_date:desc"

# Caps for the cross-module filter endpoints. Keep in sync with the
# contract in docs/technical/payments/cross-module-summaries.md.
_FILTER_IDS_CAP = 1000


class PaymentService:
    """List / get for ``Payment``."""

    @staticmethod
    async def list(
        db: AsyncSession,
        clinic_id: UUID,
        *,
        date_from: date | None = None,
        date_to: date | None = None,
        method: str | None = None,
        patient_id: UUID | None = None,
        page: int = 1,
        page_size: int = 20,
        has_refunds: bool | None = None,
        has_unallocated: bool | None = None,
        amount_min: Decimal | None = None,
        amount_max: Decimal | None = None,
        sort: str | None = None,
    ) -> tuple[list[Payment], int]:
        filters = [Payment.clinic_id == clinic_id]
        if date_from is not None:
            filters.append(Payment.payment_date >= date_from)
        if date_to is not None:
            filters.append(Payment.payment_date <= date_to)
        if method:
            filters.append(Payment.method == method)
        if patient_id:
            filters.append(Payment.patient_id == patient_id)
        if amount_min is not None:
            filters.append(Payment.amount >= amount_min)
        if amount_max is not None:
            filters.append(Payment.amount <= amount_max)

        if has_refunds is not None:
            refund_exists = select(Refund.id).where(Refund.payment_id == Payment.id).exists()
            filters.append(refund_exists if has_refunds else ~refund_exists)

        if has_unallocated is not None:
            # "unallocated" semantically means: at least one allocation
            # targets ``on_account``. The on_account balance is
            # reassignable, so it counts as not-yet-bound work.
            on_account_exists = (
                select(PaymentAllocation.id)
                .where(
                    PaymentAllocation.payment_id == Payment.id,
                    PaymentAllocation.target_type == "on_account",
                )
                .exists()
            )
            filters.append(on_account_exists if has_unallocated else ~on_account_exists)

        total_result = await db.execute(select(func.count(Payment.id)).where(*filters))
        total = total_result.scalar() or 0

        offset = (page - 1) * page_size
        query = (
            select(Payment)
            .where(*filters)
            .options(
                selectinload(Payment.allocations),
                selectinload(Payment.refunds),
                joinedload(Payment.recorder),
                joinedload(Payment.patient),
            )
            .order_by(
                parse_sort(sort, _PAYMENT_SORT_ALLOW, _PAYMENT_SORT_DEFAULT),
                desc(Payment.created_at),
                Payment.id,
            )
            .offset(offset)
            .limit(page_size)
        )
        result = await db.execute(query)
        items = list(result.scalars().unique().all())
        return items, total

    @staticmethod
    async def get(db: AsyncSession, clinic_id: UUID, payment_id: UUID) -> Payment | None:
        result = await db.execute(
            select(Payment)
            .where(Payment.id == payment_id, Payment.clinic_id == clinic_id)
            .options(
                selectinload(Payment.allocations),
                selectinload(Payment.refunds),
                joinedload(Payment.recorder),
                joinedload(Payment.patient),
            )
        )
        return result.scalars().unique().one_or_none()


async def _refund_adjusted_allocation_total(
    db: AsyncSession,
    clinic_id: UUID,
    *,
    target_type: str,
    budget_id: UUID | None = None,
    patient_id: UUID | None = None,
    reserved_only: bool = False,
) -> Decimal:
    """FIN-03 (financial architecture program F4): Σ allocation amount,
    net of each underlying payment's own refunds — the same proportional
    "imputed minus its share of the payment's refunds" idiom
    ``compute_paid_summary`` (billing) already uses for invoices,
    applied here to a plain ``PaymentAllocation`` sum instead of
    ``InvoicePayment``. Without this, a budget's "cobrado" stayed at the
    full original amount forever even after the underlying payment was
    partially or fully refunded — refund-unaware by construction, not
    merely incomplete.

    GitHub #74 (DF-73): ``patient_id`` scopes the sum to one patient
    (needed by billing's receivable summary, never a clinic-wide
    aggregate — same gotcha as every other patient-scoped query in this
    module); ``reserved_only`` narrows to SET-01 reserved-advance rows
    (``reserved_for_budget_id IS NOT NULL``) so a reservation's own
    refund-adjusted total can be computed with the identical idiom
    instead of duplicating it unrefunded.
    """
    filters = [
        PaymentAllocation.clinic_id == clinic_id,
        PaymentAllocation.target_type == target_type,
    ]
    if budget_id is not None:
        filters.append(PaymentAllocation.budget_id == budget_id)
    if reserved_only:
        filters.append(PaymentAllocation.reserved_for_budget_id.is_not(None))

    query = select(PaymentAllocation.payment_id, func.sum(PaymentAllocation.amount)).where(*filters)
    if patient_id is not None:
        query = query.join(Payment, Payment.id == PaymentAllocation.payment_id).where(
            Payment.patient_id == patient_id
        )
    rows = await db.execute(query.group_by(PaymentAllocation.payment_id))
    imputed_per_payment: dict[UUID, Decimal] = dict(rows.all())
    if not imputed_per_payment:
        return Decimal("0")

    payment_ids = list(imputed_per_payment.keys())
    payment_rows = await db.execute(
        select(Payment.id, Payment.amount).where(Payment.id.in_(payment_ids))
    )
    payment_amount: dict[UUID, Decimal] = dict(payment_rows.all())

    refund_rows = await db.execute(
        select(Refund.payment_id, func.coalesce(func.sum(Refund.amount), Decimal("0")))
        .where(Refund.payment_id.in_(payment_ids))
        .group_by(Refund.payment_id)
    )
    refunded_per_payment: dict[UUID, Decimal] = dict(refund_rows.all())

    total = Decimal("0")
    for payment_id, imputed in imputed_per_payment.items():
        full_amount = payment_amount.get(payment_id, imputed)
        refunded = refunded_per_payment.get(payment_id, Decimal("0"))
        adjustment = refunded * (imputed / full_amount) if full_amount > 0 else Decimal("0")
        total += imputed - adjustment
    return total


async def _clinic_local_range_utc(
    db: AsyncSession, clinic_id: UUID, date_from: date, date_to: date
) -> tuple[datetime, datetime]:
    """UTC instants bounding the half-open clinic-local window
    ``[date_from 00:00 local, date_to+1 00:00 local)`` (GitHub #164).

    Every ``Refund.refunded_at`` range filter in this module used to
    combine the boundary dates at raw UTC midnight — for any clinic not
    at UTC+00:00, a refund near local midnight landed in the wrong
    calendar day (and, right at a month/year boundary, the wrong
    period). Mirrors ``clinic_day_bounds``' own per-day construction,
    just spanning the whole ``[date_from, date_to]`` range in one call.
    """
    zone = await clinic_zone_for(db, clinic_id)
    start = datetime(date_from.year, date_from.month, date_from.day, tzinfo=zone)
    end_day = date_to + timedelta(days=1)
    end = datetime(end_day.year, end_day.month, end_day.day, tzinfo=zone)
    return start.astimezone(UTC), end.astimezone(UTC)


async def _net_paid_by_patient(
    db: AsyncSession, clinic_id: UUID, patient_ids: list[UUID] | None = None
) -> dict[UUID, Decimal]:
    """Per-patient net paid, currency-correct (GitHub #158, DF-… CUR-reports).

    ``Σ Payment.base_currency_equivalent − Σ (Refund.amount converted via
    its own payment's base_currency_equivalent/amount ratio)``. A raw
    ``Σ Payment.amount``/``Σ Refund.amount`` mixes currencies the moment a
    clinic collects in both the organization's base and secondary
    currency (CUR-04) — only ``base_currency_equivalent`` is safe to sum
    across more than one payment, same invariant ``LedgerService
    .get_patient_ledger`` already applies per-patient; this is the same
    conversion, vectorized across patients via SQL instead of a Python
    loop. Shared by every cross-patient/cross-payment aggregate below
    that was previously summing the native, currency-mixed columns.
    """
    paid_filters = [Payment.clinic_id == clinic_id]
    if patient_ids is not None:
        paid_filters.append(Payment.patient_id.in_(patient_ids))
    paid_rows = await db.execute(
        select(
            Payment.patient_id,
            func.coalesce(func.sum(Payment.base_currency_equivalent), Decimal("0")),
        )
        .where(*paid_filters)
        .group_by(Payment.patient_id)
    )
    paid_per_patient: dict[UUID, Decimal] = dict(paid_rows.all())

    refund_filters = [Payment.clinic_id == clinic_id]
    if patient_ids is not None:
        refund_filters.append(Payment.patient_id.in_(patient_ids))
    refunded_rows = await db.execute(
        select(
            Payment.patient_id,
            func.coalesce(
                func.sum(Refund.amount * Payment.base_currency_equivalent / Payment.amount),
                Decimal("0"),
            ),
        )
        .join(Refund, Refund.payment_id == Payment.id)
        .where(*refund_filters)
        .group_by(Payment.patient_id)
    )
    refunded_per_patient: dict[UUID, Decimal] = dict(refunded_rows.all())

    return {
        pid: paid_per_patient.get(pid, Decimal("0")) - refunded_per_patient.get(pid, Decimal("0"))
        for pid in set(paid_per_patient) | set(refunded_per_patient)
    }


async def _earned_gross_by_patient(
    db: AsyncSession, clinic_id: UUID, patient_ids: list[UUID] | None = None
) -> dict[UUID, Decimal]:
    """Per-patient Σ gross (tax-inclusive) earned amount (GitHub #159).

    FIN-01's convention — each entry's own frozen ``vat_rate``, zeroed
    when the clinic's taxation is disabled — applied here to every
    remaining cross-patient aggregate that was still comparing *net*
    production against *gross* payments (``LedgerService
    .get_patient_ledger`` and ``summaries_by_patients`` already got this
    fix; this is the same formula, vectorized via SQL for the rest).
    """
    taxation_enabled = await taxation_enabled_for_clinic(db, clinic_id)
    filters = [PatientEarnedEntry.clinic_id == clinic_id]
    if patient_ids is not None:
        filters.append(PatientEarnedEntry.patient_id.in_(patient_ids))

    if taxation_enabled:
        gross_expr = PatientEarnedEntry.amount + (
            PatientEarnedEntry.amount
            * func.coalesce(PatientEarnedEntry.vat_rate, Decimal("0"))
            / Decimal("100")
        )
    else:
        gross_expr = PatientEarnedEntry.amount

    rows = await db.execute(
        select(PatientEarnedEntry.patient_id, func.coalesce(func.sum(gross_expr), Decimal("0")))
        .where(*filters)
        .group_by(PatientEarnedEntry.patient_id)
    )
    return dict(rows.all())


async def _fifo_unpaid_entries(
    db: AsyncSession,
    clinic_id: UUID,
    patient_id: UUID,
    net_paid: Decimal,
    taxation_enabled: bool,
) -> list[tuple[PatientEarnedEntry, Decimal]]:
    """Walk one patient's earned entries oldest-first, consuming
    ``net_paid`` against each entry's *gross* (tax-inclusive) amount.

    Returns ``(entry, unpaid_gross_amount)`` for every entry FIFO leaves
    not fully covered, oldest first. Shared by ``compute_pending_charges``
    (single patient) and ``aging_receivables`` (#160: the oldest entry in
    THIS list — not the patient's oldest entry overall, which stays the
    age anchor even once paid off — is the correct bucketing anchor).

    GitHub #176: a reversed treatment's original entry and its negative
    compensating entry (``reverses_entry_id``, FIN-13) must never both
    reach the FIFO walk below. The loop consumes ``net_paid`` against
    each entry *independently and chronologically* — it has no concept
    of "this later negative entry cancels that earlier positive one,"
    so a compensation arriving after its original had already been
    appended to ``unpaid`` left the fully-reversed original's full gross
    amount stuck in the pending-charges suggestion forever (the negative
    entry's own amount just inflated ``remaining`` uselessly, with no
    later entry left to apply it to). Excluding both sides of every
    matched pair up front — rather than trying to net them inside the
    loop — keeps the simple oldest-first consumption correct for every
    other entry's relative order.
    """
    reversed_originals = select(PatientEarnedEntry.reverses_entry_id).where(
        PatientEarnedEntry.clinic_id == clinic_id,
        PatientEarnedEntry.patient_id == patient_id,
        PatientEarnedEntry.reverses_entry_id.is_not(None),
    )
    result = await db.execute(
        select(PatientEarnedEntry)
        .where(
            PatientEarnedEntry.clinic_id == clinic_id,
            PatientEarnedEntry.patient_id == patient_id,
            PatientEarnedEntry.reverses_entry_id.is_(None),
            PatientEarnedEntry.id.not_in(reversed_originals),
        )
        .order_by(PatientEarnedEntry.performed_at)
    )
    earned = list(result.scalars().all())

    remaining = net_paid
    unpaid: list[tuple[PatientEarnedEntry, Decimal]] = []
    for entry in earned:
        rate = entry.vat_rate if (taxation_enabled and entry.vat_rate is not None) else Decimal("0")
        gross = entry.amount + (entry.amount * rate / Decimal("100"))
        if remaining >= gross:
            remaining -= gross
            continue
        unpaid_amount = gross - max(Decimal("0"), remaining)
        remaining = Decimal("0")
        unpaid.append((entry, unpaid_amount))
    return unpaid


class PaymentReadService:
    """Narrow public surface other modules read.

    Billing reads from here to render "cobrado del presupuesto" on
    budget detail. Keep this surface minimal — additions need an ADR.
    """

    @staticmethod
    async def get_allocations_for_budget(
        db: AsyncSession, clinic_id: UUID, budget_id: UUID
    ) -> list[PaymentAllocation]:
        result = await db.execute(
            select(PaymentAllocation)
            .where(
                PaymentAllocation.clinic_id == clinic_id,
                PaymentAllocation.target_type == "budget",
                PaymentAllocation.budget_id == budget_id,
            )
            .options(joinedload(PaymentAllocation.payment))
            .order_by(PaymentAllocation.created_at)
        )
        return list(result.scalars().unique().all())

    @staticmethod
    async def total_collected_for_budget(
        db: AsyncSession, clinic_id: UUID, budget_id: UUID
    ) -> Decimal:
        return await _refund_adjusted_allocation_total(
            db, clinic_id, target_type="budget", budget_id=budget_id
        )

    @staticmethod
    async def refund_adjusted_on_account_total(
        db: AsyncSession, clinic_id: UUID, patient_id: UUID, *, reserved_only: bool = False
    ) -> Decimal:
        """GitHub #74 (DF-73): one patient's on-account allocations, net
        of each underlying payment's own refunds — billing's receivable
        summary needs this instead of a raw, refund-unaware
        ``PaymentAllocation`` sum (a fully-refunded on-account payment
        must not keep contributing to available credit). ``reserved_only``
        returns the same figure narrowed to SET-01 reserved-advance rows.
        """
        return await _refund_adjusted_allocation_total(
            db,
            clinic_id,
            target_type="on_account",
            patient_id=patient_id,
            reserved_only=reserved_only,
        )

    # --- Cross-module bulk summaries (for /budgets and /patients lists) ---
    #
    # These are read-only, off-books-safe aggregates other modules' list
    # pages consume via slot fillers. The hosting modules never import
    # payments — they only know the slot name + the endpoint shape. See
    # docs/technical/payments/cross-module-summaries.md for contract.

    @staticmethod
    async def summaries_by_budgets(
        db: AsyncSession,
        clinic_id: UUID,
        budget_ids: list[UUID],
    ) -> dict[UUID, BudgetSummaryByIds]:
        """Bulk collected/pending/payment_status per budget id.

        Pure payments axis: ``collected = Σ allocation.amount`` to this
        budget, net of each underlying payment's own refunds (FIN-03) —
        never compared to invoiced totals (off-books safe).
        """
        if not budget_ids:
            return {}

        # Per-(budget, payment) imputed amounts, bulk — avoids an N+1
        # per-budget query for what is otherwise the same per-payment
        # refund-proportioning _refund_adjusted_allocation_total does.
        alloc_rows = await db.execute(
            select(
                PaymentAllocation.budget_id,
                PaymentAllocation.payment_id,
                func.sum(PaymentAllocation.amount),
            )
            .where(
                PaymentAllocation.clinic_id == clinic_id,
                PaymentAllocation.target_type == "budget",
                PaymentAllocation.budget_id.in_(budget_ids),
            )
            .group_by(PaymentAllocation.budget_id, PaymentAllocation.payment_id)
        )
        imputed_rows = alloc_rows.all()
        payment_ids = list({row[1] for row in imputed_rows})

        payment_amount: dict[UUID, Decimal] = {}
        refunded_per_payment: dict[UUID, Decimal] = {}
        if payment_ids:
            payment_amount_rows = await db.execute(
                select(Payment.id, Payment.amount).where(Payment.id.in_(payment_ids))
            )
            payment_amount = dict(payment_amount_rows.all())

            refund_rows = await db.execute(
                select(Refund.payment_id, func.coalesce(func.sum(Refund.amount), Decimal("0")))
                .where(Refund.payment_id.in_(payment_ids))
                .group_by(Refund.payment_id)
            )
            refunded_per_payment = dict(refund_rows.all())

        collected_per_budget: dict[UUID, Decimal] = {}
        for budget_id, payment_id, imputed in imputed_rows:
            full_amount = payment_amount.get(payment_id, imputed)
            refunded = refunded_per_payment.get(payment_id, Decimal("0"))
            adjustment = refunded * (imputed / full_amount) if full_amount > 0 else Decimal("0")
            collected_per_budget[budget_id] = collected_per_budget.get(budget_id, Decimal("0")) + (
                imputed - adjustment
            )

        # Per-budget total_with_tax. ``Budget.total`` is the post-discount
        # tax-inclusive total in this codebase (see budget/models.py
        # comment and PDF service). Reads from budgets table — legal
        # because ``payments.depends`` includes ``budget``.
        budget_rows = await db.execute(
            select(Budget.id, Budget.total).where(
                Budget.clinic_id == clinic_id,
                Budget.id.in_(budget_ids),
                Budget.deleted_at.is_(None),
            )
        )
        out: dict[UUID, BudgetSummaryByIds] = {}
        for budget_id, total in budget_rows.all():
            total_dec = Decimal(total or 0)
            collected = collected_per_budget.get(budget_id, Decimal("0"))
            if collected <= 0:
                status_: Literal["unpaid", "partial", "paid"] = "unpaid"
            elif collected >= total_dec and total_dec > 0:
                status_ = "paid"
            else:
                status_ = "partial"
            pending = max(Decimal("0"), total_dec - collected)
            out[budget_id] = BudgetSummaryByIds(
                collected=collected,
                pending=pending,
                payment_status=status_,
            )
        return out

    @staticmethod
    async def summaries_by_patients(
        db: AsyncSession,
        clinic_id: UUID,
        patient_ids: list[UUID],
    ) -> dict[UUID, PatientSummaryByIds]:
        """Bulk total_paid/debt/on_account_balance per patient id.

        Mirrors ``LedgerService.get_patient_ledger`` aggregation but in
        bulk and without the timeline. ``debt = max(0, earned − net_paid)``
        — never compared to invoiced totals.
        """
        if not patient_ids:
            return {}

        # GitHub #158 (currency) + #159 (tax-gross): both via the shared
        # helpers — net_paid sums base_currency_equivalent (not the
        # native, currency-mixed amount), earned_gross applies each
        # entry's own frozen vat_rate (not net production).
        net_paid_per_patient = await _net_paid_by_patient(db, clinic_id, patient_ids)
        earned_gross_per_patient = await _earned_gross_by_patient(db, clinic_id, patient_ids)

        on_account_rows = await db.execute(
            select(
                Payment.patient_id,
                func.coalesce(func.sum(PaymentAllocation.amount), Decimal("0")),
            )
            .join(Payment, Payment.id == PaymentAllocation.payment_id)
            .where(
                Payment.clinic_id == clinic_id,
                Payment.patient_id.in_(patient_ids),
                PaymentAllocation.target_type == "on_account",
            )
            .group_by(Payment.patient_id)
        )
        on_account_per_patient: dict[UUID, Decimal] = dict(on_account_rows.all())

        out: dict[UUID, PatientSummaryByIds] = {}
        for pid in patient_ids:
            net_paid = net_paid_per_patient.get(pid, Decimal("0"))
            earned_gross = earned_gross_per_patient.get(pid, Decimal("0"))
            debt = max(Decimal("0"), earned_gross - net_paid)
            out[pid] = PatientSummaryByIds(
                total_paid=net_paid,
                debt=debt,
                on_account_balance=on_account_per_patient.get(pid, Decimal("0")),
            )
        return out

    @staticmethod
    async def budget_ids_by_payment_status(
        db: AsyncSession,
        clinic_id: UUID,
        statuses: list[Literal["unpaid", "partial", "paid"]],
        *,
        patient_id: UUID | None = None,
        assigned_professional_id: UUID | None = None,
        cap: int = _FILTER_IDS_CAP,
    ) -> tuple[list[UUID], bool]:
        """Return budget ids whose payment status is in ``statuses``.

        Reads ``Budget.total`` (legal cross-read since budget ∈
        payments.depends) and ``PaymentAllocation`` and combines them
        per budget. Off-books safe: never touches invoice tables.
        """
        if not statuses:
            return [], False

        # Per-budget collected, joined to budgets for total + filters.
        alloc_subq = (
            select(
                PaymentAllocation.budget_id.label("budget_id"),
                func.coalesce(func.sum(PaymentAllocation.amount), Decimal("0")).label("collected"),
            )
            .where(
                PaymentAllocation.clinic_id == clinic_id,
                PaymentAllocation.target_type == "budget",
                PaymentAllocation.budget_id.isnot(None),
            )
            .group_by(PaymentAllocation.budget_id)
            .subquery()
        )

        query = (
            select(Budget.id, Budget.total, alloc_subq.c.collected)
            .outerjoin(alloc_subq, alloc_subq.c.budget_id == Budget.id)
            .where(
                Budget.clinic_id == clinic_id,
                Budget.deleted_at.is_(None),
            )
            .order_by(Budget.created_at.desc())
        )
        if patient_id is not None:
            query = query.where(Budget.patient_id == patient_id)
        if assigned_professional_id is not None:
            query = query.where(Budget.assigned_professional_id == assigned_professional_id)

        # We over-fetch by cap+1 to know whether to set ``truncated``.
        result = await db.execute(query.limit(cap + 1))

        wanted = set(statuses)
        ids: list[UUID] = []
        truncated = False
        for budget_id, total, collected in result.all():
            collected = collected or Decimal("0")
            total_dec = Decimal(total or 0)
            if collected <= 0:
                status_ = "unpaid"
            elif collected >= total_dec and total_dec > 0:
                status_ = "paid"
            else:
                status_ = "partial"
            if status_ not in wanted:
                continue
            if len(ids) >= cap:
                truncated = True
                break
            ids.append(budget_id)
        return ids, truncated

    @staticmethod
    async def patient_ids_with_debt(
        db: AsyncSession,
        clinic_id: UUID,
        min_debt: Decimal = Decimal("0.01"),
        cap: int = _FILTER_IDS_CAP,
    ) -> tuple[list[UUID], bool]:
        """Return patient ids whose ``earned_gross − net_paid >= min_debt``.

        Off-books safe: debt is computed from the earned ledger and the
        net-of-refunds payment sum, exactly like
        ``LedgerService.get_patient_ledger.clinic_receivable``. Never
        joined to invoice tables.

        GitHub #158 (currency) + #159 (tax-gross): both via the shared
        helpers — a raw ``Σ Payment.amount``/``Σ Refund.amount`` mixes
        currencies once a clinic collects in more than one (CUR-04), and
        comparing *net* earned production against *gross* payments
        manufactured a phantom debt reduction equal to the tax on every
        taxed treatment.
        """
        net_paid_per_patient = await _net_paid_by_patient(db, clinic_id)
        earned_gross_per_patient = await _earned_gross_by_patient(db, clinic_id)

        ids: list[UUID] = []
        truncated = False
        # Patients with earned_gross > 0 are the only ones that could
        # possibly have debt (debt = earned_gross - net_paid).
        for pid, earned_gross in earned_gross_per_patient.items():
            net_paid = net_paid_per_patient.get(pid, Decimal("0"))
            debt = earned_gross - net_paid
            if debt >= min_debt:
                if len(ids) >= cap:
                    truncated = True
                    break
                ids.append(pid)
        return ids, truncated


# --- Ledger -----------------------------------------------------------


class LedgerService:
    """Patient-level KPIs + chronological timeline."""

    @staticmethod
    async def get_patient_ledger(
        db: AsyncSession, clinic_id: UUID, patient_id: UUID, currency: str
    ) -> PatientLedger:
        # CUR-04: sums base_currency_equivalent, not amount — a patient's
        # payments can now span both the organization's base and
        # secondary currency, and only the equivalent is safe to sum
        # across them (invariant #18). Equal to amount exactly for every
        # payment before CUR-04 and the overwhelming majority after it.
        total_paid_row = await db.execute(
            select(
                func.coalesce(func.sum(Payment.base_currency_equivalent), Decimal("0")),
            ).where(Payment.clinic_id == clinic_id, Payment.patient_id == patient_id)
        )
        total_paid: Decimal = total_paid_row.scalar_one()

        # Refund.amount is denominated in its own payment's native
        # currency (§11) — converted here via that payment's own
        # amount/base_currency_equivalent ratio, the same proportional
        # idiom compute_paid_summary (billing) and
        # _refund_adjusted_allocation_total (FIN-03, below) already use
        # for refund netting, just applied to currency conversion instead
        # of partial-coverage imputation.
        refund_rows = await db.execute(
            select(Refund.amount, Payment.amount, Payment.base_currency_equivalent)
            .join(Payment, Payment.id == Refund.payment_id)
            .where(Payment.clinic_id == clinic_id, Payment.patient_id == patient_id)
        )
        total_refunded = Decimal("0")
        for refund_amount, payment_amount, payment_base_equivalent in refund_rows.all():
            if payment_amount > 0:
                total_refunded += refund_amount * (payment_base_equivalent / payment_amount)

        net_paid = total_paid - total_refunded

        total_earned_row = await db.execute(
            select(func.coalesce(func.sum(PatientEarnedEntry.amount), Decimal("0"))).where(
                PatientEarnedEntry.clinic_id == clinic_id,
                PatientEarnedEntry.patient_id == patient_id,
            )
        )
        total_earned: Decimal = total_earned_row.scalar_one()

        # FIN-01 (financial architecture program F4): `patient_credit`/
        # `clinic_receivable` must compare against the tax-INCLUSIVE
        # amount the patient actually owes/paid, never the net clinical
        # production above (`total_earned`, deliberately kept as its own,
        # separate, net-of-tax metric — "net clinical production" and
        # "gross patient charges" are two distinct numbers, never
        # conflated, per the four-number receivable model). Comparing
        # gross payments against a net `total_earned` manufactured a
        # phantom credit equal to the tax: a €100 net + €21 VAT treatment,
        # paid in full for €121, read as "€21 overpaid" even though
        # nothing was actually overpaid. Each entry's own frozen
        # `vat_rate` is used (never re-derived from today's catalog), and
        # the org's current `taxation_enabled` flag zeroes it out exactly
        # like `InvoiceService.calculate_item_totals` already does for a
        # new invoice line — never retroactively changing a line's own
        # stored classification, only this calculation's output.
        taxation_enabled = await taxation_enabled_for_clinic(db, clinic_id)
        entries_for_gross = await db.execute(
            select(PatientEarnedEntry.amount, PatientEarnedEntry.vat_rate).where(
                PatientEarnedEntry.clinic_id == clinic_id,
                PatientEarnedEntry.patient_id == patient_id,
            )
        )
        total_earned_gross = Decimal("0")
        for amount, vat_rate in entries_for_gross.all():
            rate = vat_rate if (taxation_enabled and vat_rate is not None) else Decimal("0")
            total_earned_gross += amount + (amount * rate / Decimal("100"))

        on_account_row = await db.execute(
            select(func.coalesce(func.sum(PaymentAllocation.amount), Decimal("0")))
            .join(Payment, Payment.id == PaymentAllocation.payment_id)
            .where(
                Payment.clinic_id == clinic_id,
                Payment.patient_id == patient_id,
                PaymentAllocation.target_type == "on_account",
            )
        )
        on_account_balance: Decimal = on_account_row.scalar_one()

        # SET-01: the reserved subset of on_account_balance, informational
        # here (see PatientLedger.reserved_advance's own docstring for why
        # this ledger isn't where the exclusion is actually enforced).
        reserved_advance_row = await db.execute(
            select(func.coalesce(func.sum(PaymentAllocation.amount), Decimal("0")))
            .join(Payment, Payment.id == PaymentAllocation.payment_id)
            .where(
                Payment.clinic_id == clinic_id,
                Payment.patient_id == patient_id,
                PaymentAllocation.target_type == "on_account",
                PaymentAllocation.reserved_for_budget_id.is_not(None),
            )
        )
        reserved_advance: Decimal = reserved_advance_row.scalar_one()

        timeline = await LedgerService._build_timeline(db, clinic_id, patient_id)

        return PatientLedger(
            patient_id=patient_id,
            currency=currency,
            total_paid=net_paid,
            total_earned=total_earned,
            total_earned_gross=total_earned_gross,
            patient_credit=max(Decimal("0"), net_paid - total_earned_gross),
            clinic_receivable=max(Decimal("0"), total_earned_gross - net_paid),
            on_account_balance=on_account_balance,
            reserved_advance=reserved_advance,
            timeline=timeline,
        )

    @staticmethod
    async def _build_timeline(
        db: AsyncSession, clinic_id: UUID, patient_id: UUID
    ) -> list[LedgerEntry]:
        entries: list[LedgerEntry] = []

        # Payments
        result = await db.execute(
            select(Payment)
            .where(Payment.clinic_id == clinic_id, Payment.patient_id == patient_id)
            .options(selectinload(Payment.allocations))
            .order_by(Payment.payment_date)
        )
        for p in result.scalars().all():
            # GitHub #189: surface the first reserved allocation, if any —
            # the realistic shape (one allocation per payment) covers the
            # UI's "inspect + release" need without a second query.
            reserved = next((a for a in p.allocations if a.reserved_for_budget_id), None)
            entries.append(
                LedgerEntry(
                    entry_type="payment",
                    occurred_at=datetime.combine(p.payment_date, datetime.min.time(), tzinfo=UTC),
                    amount=p.amount,
                    base_currency_equivalent=p.base_currency_equivalent,
                    reserved_for_budget_id=reserved.reserved_for_budget_id if reserved else None,
                    reserved_amount=reserved.amount if reserved else None,
                    reference_id=p.id,
                    description=p.method,
                )
            )

        # Refunds
        result = await db.execute(
            select(Refund)
            .join(Payment, Payment.id == Refund.payment_id)
            .where(Payment.clinic_id == clinic_id, Payment.patient_id == patient_id)
        )
        for r in result.scalars().all():
            entries.append(
                LedgerEntry(
                    entry_type="refund",
                    occurred_at=r.refunded_at,
                    amount=-r.amount,
                    reference_id=r.id,
                    description=r.reason_code,
                )
            )

        # Earned — enriched with treatment + catalog + performer data
        # in one round-trip so the patient timeline can show "Empaste
        # composite · realizado · Dra. García" instead of the bare
        # ``source_event`` string. Raw text() keeps the payments
        # module's CLAUDE.md contract (no Python imports from
        # ``odontogram`` / ``treatment_plan`` / ``auth``); we read the
        # shared tables via SQL only.
        from sqlalchemy import text

        result = await db.execute(
            text(
                """
                SELECT pe.id, pe.amount, pe.performed_at, pe.source_event,
                       pe.description AS row_description,
                       pe.treatment_id, pe.professional_id,
                       t.status AS treatment_status,
                       ci.names AS catalog_names,
                       u.first_name AS prof_first_name,
                       u.last_name AS prof_last_name
                FROM patient_earned_entries pe
                LEFT JOIN treatments t ON t.id = pe.treatment_id
                LEFT JOIN treatment_catalog_items ci ON ci.id = pe.catalog_item_id
                LEFT JOIN users u ON u.id = pe.professional_id
                WHERE pe.clinic_id = :clinic_id AND pe.patient_id = :patient_id
                """
            ),
            {"clinic_id": str(clinic_id), "patient_id": str(patient_id)},
        )
        for row in result.mappings():
            catalog_names = row["catalog_names"] or {}
            # Catalog names are stored as i18n JSONB; resolve through the
            # shared priority chain (es → en → … → any non-empty).
            treatment_name: str | None = None
            if isinstance(catalog_names, dict):
                treatment_name = catalog_name(catalog_names)
            prof_first = row["prof_first_name"] or ""
            prof_last = row["prof_last_name"] or ""
            prof_name = f"{prof_first} {prof_last}".strip() or None
            # Display label fallback chain: catalog name (joined) →
            # snapshot ``description`` (writer-supplied human label,
            # e.g. multi-session label or migration debt context) →
            # bare ``source_event`` so the row is never label-less.
            display_description = treatment_name or row["row_description"] or row["source_event"]
            entries.append(
                LedgerEntry(
                    entry_type="earned",
                    occurred_at=row["performed_at"],
                    amount=row["amount"],
                    reference_id=row["id"],
                    description=display_description,
                    treatment_id=row["treatment_id"],
                    treatment_name=treatment_name,
                    treatment_status=row["treatment_status"],
                    professional_id=row["professional_id"],
                    professional_name=prof_name,
                )
            )

        entries.sort(key=lambda x: x.occurred_at)
        return entries

    @staticmethod
    async def compute_pending_charges(
        db: AsyncSession, clinic_id: UUID, patient_id: UUID
    ) -> list[dict]:
        """Return earned entries that are not yet covered by net payments.

        FIFO virtual settle: walk earned entries in chronological order,
        deduct net paid; whatever remains uncovered is the patient's
        outstanding balance. No FK between Payment and earned entries —
        the order alone implies the assignment. Reception uses this
        directly from the patient "Pagos" tab to know what to charge
        when the patient leaves the box.

        GitHub #158 (currency) + #159 (tax-gross): ``net_paid`` is
        currency-correct (``_net_paid_by_patient``, sums
        ``base_currency_equivalent`` rather than the native, potentially
        mixed-currency ``amount``) and each entry is consumed at its
        *gross* tax-inclusive amount (``_fifo_unpaid_entries``), not its
        net production amount — otherwise a taxed entry's VAT portion
        read as still pending even once the patient had actually paid it.
        """
        net_paid_per_patient = await _net_paid_by_patient(db, clinic_id, [patient_id])
        net_paid = net_paid_per_patient.get(patient_id, Decimal("0"))
        taxation_enabled = await taxation_enabled_for_clinic(db, clinic_id)
        unpaid_entries = await _fifo_unpaid_entries(
            db, clinic_id, patient_id, net_paid, taxation_enabled
        )

        return [
            {
                "entry_id": str(entry.id),
                "treatment_id": str(entry.treatment_id),
                "session_id": str(entry.source_session_id) if entry.source_session_id else None,
                "description": entry.description,
                "amount": str(unpaid_amount),
                "occurred_at": entry.performed_at.isoformat(),
            }
            for entry, unpaid_amount in unpaid_entries
        ]


# --- Reports ----------------------------------------------------------


class PaymentReportsService:
    """Clinic-wide payment reports.

    Aggregations are paginated/bounded by the date range — never scan
    unbounded. Indexes ``idx_payments_clinic_date`` /
    ``idx_refund_clinic_date`` / ``idx_earned_clinic_performed``
    support the where-clauses.
    """

    @staticmethod
    async def summary(
        db: AsyncSession,
        clinic_id: UUID,
        currency: str,
        date_from: date,
        date_to: date,
    ) -> PaymentsSummary:
        # Collected (gross). GitHub #158: base_currency_equivalent, not the
        # native, potentially currency-mixed ``amount`` (CUR-04).
        result = await db.execute(
            select(
                func.coalesce(func.sum(Payment.base_currency_equivalent), Decimal("0")),
                func.count(Payment.id),
            ).where(
                Payment.clinic_id == clinic_id,
                Payment.payment_date >= date_from,
                Payment.payment_date <= date_to,
            )
        )
        total_collected, payment_count = result.one()

        # Refunded. GitHub #158: converted via each refund's own payment
        # ratio, same as ``LedgerService.get_patient_ledger``. GitHub
        # #164: the refund window uses the clinic's own local calendar
        # day, not a raw UTC midnight combine() — a refund just after
        # local midnight in a UTC+ clinic (or just before, in a UTC-
        # clinic) used to fall in the wrong day/period.
        dt_from, dt_to = await _clinic_local_range_utc(db, clinic_id, date_from, date_to)
        result = await db.execute(
            select(
                func.coalesce(
                    func.sum(Refund.amount * Payment.base_currency_equivalent / Payment.amount),
                    Decimal("0"),
                ),
                func.count(Refund.id),
            )
            .join(Payment, Payment.id == Refund.payment_id)
            .where(
                Refund.clinic_id == clinic_id,
                Refund.refunded_at >= dt_from,
                Refund.refunded_at < dt_to,
            )
        )
        total_refunded, refund_count = result.one()

        # Patient credit / clinic receivable totals — sum across patients
        # who fall on each side of the (paid − earned) inequality.
        # Implemented in app code from per-patient aggregates.
        patient_credit_total, clinic_receivable_total = await PaymentReportsService._patient_totals(
            db, clinic_id
        )

        net = total_collected - total_refunded
        refund_ratio = float(total_refunded / total_collected) if total_collected else 0.0

        return PaymentsSummary(
            period_start=date_from,
            period_end=date_to,
            currency=currency,
            total_collected=total_collected,
            total_refunded=total_refunded,
            net_collected=net,
            patient_credit_total=patient_credit_total,
            clinic_receivable_total=clinic_receivable_total,
            refund_ratio=refund_ratio,
            payment_count=payment_count,
            refund_count=refund_count,
        )

    @staticmethod
    async def _patient_totals(db: AsyncSession, clinic_id: UUID) -> tuple[Decimal, Decimal]:
        """Sum per-patient credit and receivable across the clinic.

        GitHub #158 (currency) + #159 (tax-gross): via the shared
        helpers — net_paid sums base_currency_equivalent (not the
        native, currency-mixed amount), earned_gross applies each
        entry's own frozen vat_rate (not net production), same
        convention as ``LedgerService.get_patient_ledger``.
        """
        net_paid_per_patient = await _net_paid_by_patient(db, clinic_id)
        earned_gross_per_patient = await _earned_gross_by_patient(db, clinic_id)

        patient_credit = Decimal("0")
        clinic_receivable = Decimal("0")
        patient_ids = set(net_paid_per_patient.keys()) | set(earned_gross_per_patient.keys())
        for pid in patient_ids:
            net_paid = net_paid_per_patient.get(pid, Decimal("0"))
            earned_gross = earned_gross_per_patient.get(pid, Decimal("0"))
            if net_paid > earned_gross:
                patient_credit += net_paid - earned_gross
            elif earned_gross > net_paid:
                clinic_receivable += earned_gross - net_paid

        return patient_credit, clinic_receivable

    @staticmethod
    async def by_method(
        db: AsyncSession,
        clinic_id: UUID,
        date_from: date,
        date_to: date,
    ) -> list[MethodBreakdown]:
        # GitHub #158: base_currency_equivalent, not the native,
        # potentially currency-mixed ``amount`` (CUR-04).
        result = await db.execute(
            select(
                Payment.method,
                func.coalesce(func.sum(Payment.base_currency_equivalent), Decimal("0")),
                func.count(Payment.id),
            )
            .where(
                Payment.clinic_id == clinic_id,
                Payment.payment_date >= date_from,
                Payment.payment_date <= date_to,
            )
            .group_by(Payment.method)
            .order_by(desc(func.sum(Payment.base_currency_equivalent)))
        )
        return [MethodBreakdown(method=row[0], total=row[1], count=row[2]) for row in result.all()]

    @staticmethod
    async def by_professional(
        db: AsyncSession,
        clinic_id: UUID,
        date_from: date,
        date_to: date,
    ) -> list[ProfessionalBreakdown]:
        """Earned breakdown by professional (using earned ledger).

        GitHub #164: ``performed_at`` is a ``TIMESTAMPTZ`` — windowing it
        against raw UTC midnight (instead of the clinic's own local day)
        can drop a treatment performed just after local midnight at the
        start edge, or include one from the next local day at the end
        edge, for any clinic not at UTC+00:00.
        """
        dt_from, dt_to = await _clinic_local_range_utc(db, clinic_id, date_from, date_to)
        result = await db.execute(
            select(
                PatientEarnedEntry.professional_id,
                func.coalesce(func.sum(PatientEarnedEntry.amount), Decimal("0")),
                func.count(PatientEarnedEntry.id),
            )
            .where(
                PatientEarnedEntry.clinic_id == clinic_id,
                PatientEarnedEntry.performed_at >= dt_from,
                PatientEarnedEntry.performed_at < dt_to,
            )
            .group_by(PatientEarnedEntry.professional_id)
        )
        rows = list(result.all())
        prof_ids = [r[0] for r in rows if r[0] is not None]
        names: dict[UUID, str] = {}
        if prof_ids:
            users_result = await db.execute(select(User).where(User.id.in_(prof_ids)))
            for u in users_result.scalars():
                names[u.id] = f"{u.first_name} {u.last_name}".strip()
        return [
            ProfessionalBreakdown(
                professional_id=row[0],
                professional_name=names.get(row[0]) if row[0] else None,
                total_earned=row[1],
                count=row[2],
            )
            for row in rows
        ]

    @staticmethod
    async def aging_receivables(
        db: AsyncSession,
        clinic_id: UUID,
        currency: str,
    ) -> AgingBuckets:
        """Bucket clinic_receivable per patient by the oldest still-OPEN
        earned entry (GitHub #160) — not the patient's oldest earned
        entry overall, which stayed the age anchor for the *whole*
        receivable even once that oldest charge had already been paid
        off (e.g. an old charge paid in full 120 days ago plus a new
        unpaid charge from yesterday used to land in "90+" instead of
        "0-30"). Also currency- (#158) and tax- (#159) correct:
        ``net_paid`` sums ``base_currency_equivalent`` (not the native,
        currency-mixed ``amount``) and is matched FIFO against each
        entry's *gross*, tax-inclusive amount, not net production.
        """
        net_paid_per_patient = await _net_paid_by_patient(db, clinic_id)
        earned_gross_per_patient = await _earned_gross_by_patient(db, clinic_id)
        taxation_enabled = await taxation_enabled_for_clinic(db, clinic_id)

        today = await clinic_today_for(db, clinic_id)
        buckets_data: dict[str, dict[str, object]] = {
            "0-30": {"total": Decimal("0"), "patients": set()},
            "31-60": {"total": Decimal("0"), "patients": set()},
            "61-90": {"total": Decimal("0"), "patients": set()},
            "90+": {"total": Decimal("0"), "patients": set()},
        }

        # Bounded to patients who could possibly have a receivable —
        # the FIFO walk below is one query per debtor, not per patient.
        for pid, earned_gross in earned_gross_per_patient.items():
            net_paid = net_paid_per_patient.get(pid, Decimal("0"))
            if earned_gross <= net_paid:
                continue

            unpaid_entries = await _fifo_unpaid_entries(
                db, clinic_id, pid, net_paid, taxation_enabled
            )
            if not unpaid_entries:
                continue

            oldest_at = unpaid_entries[0][0].performed_at
            receivable = sum((amount for _, amount in unpaid_entries), Decimal("0"))

            age_days = (today - oldest_at.date()).days if oldest_at else 0
            if age_days <= 30:
                key = "0-30"
            elif age_days <= 60:
                key = "31-60"
            elif age_days <= 90:
                key = "61-90"
            else:
                key = "90+"

            buckets_data[key]["total"] = buckets_data[key]["total"] + receivable
            buckets_data[key]["patients"].add(pid)  # type: ignore[union-attr]

        return AgingBuckets(
            currency=currency,
            buckets=[
                AgingBucket(
                    label=label,
                    total=data["total"],  # type: ignore[arg-type]
                    patient_count=len(data["patients"]),  # type: ignore[arg-type]
                )
                for label, data in buckets_data.items()
            ],
        )

    @staticmethod
    async def refunds_report(
        db: AsyncSession,
        clinic_id: UUID,
        currency: str,
        date_from: date,
        date_to: date,
    ) -> RefundsReport:
        # GitHub #164: half-open clinic-local day window, not raw UTC
        # midnight — see ``_clinic_local_range_utc``.
        dt_from, dt_to = await _clinic_local_range_utc(db, clinic_id, date_from, date_to)

        # By reason. GitHub #158: converted via each refund's own
        # payment ratio (CUR-04), not the native, currency-mixed amount.
        by_reason_rows = await db.execute(
            select(
                Refund.reason_code,
                func.coalesce(
                    func.sum(Refund.amount * Payment.base_currency_equivalent / Payment.amount),
                    Decimal("0"),
                ),
                func.count(Refund.id),
            )
            .join(Payment, Payment.id == Refund.payment_id)
            .where(
                Refund.clinic_id == clinic_id,
                Refund.refunded_at >= dt_from,
                Refund.refunded_at < dt_to,
            )
            .group_by(Refund.reason_code)
            .order_by(
                desc(func.sum(Refund.amount * Payment.base_currency_equivalent / Payment.amount))
            )
        )
        by_reason = [
            {"reason_code": row[0], "total": row[1], "count": row[2]}
            for row in by_reason_rows.all()
        ]

        # By method
        by_method_rows = await db.execute(
            select(
                Refund.method,
                func.coalesce(
                    func.sum(Refund.amount * Payment.base_currency_equivalent / Payment.amount),
                    Decimal("0"),
                ),
                func.count(Refund.id),
            )
            .join(Payment, Payment.id == Refund.payment_id)
            .where(
                Refund.clinic_id == clinic_id,
                Refund.refunded_at >= dt_from,
                Refund.refunded_at < dt_to,
            )
            .group_by(Refund.method)
        )
        by_method = [
            MethodBreakdown(method=row[0], total=row[1], count=row[2])
            for row in by_method_rows.all()
        ]

        total_refunded = sum((r["total"] for r in by_reason), Decimal("0"))

        # Compare against gross collected in period for ratio. GitHub
        # #158: base_currency_equivalent, not the native amount.
        collected_row = await db.execute(
            select(func.coalesce(func.sum(Payment.base_currency_equivalent), Decimal("0"))).where(
                Payment.clinic_id == clinic_id,
                Payment.payment_date >= date_from,
                Payment.payment_date <= date_to,
            )
        )
        total_collected: Decimal = collected_row.scalar_one()
        refund_ratio = float(total_refunded / total_collected) if total_collected else 0.0

        return RefundsReport(
            period_start=date_from,
            period_end=date_to,
            currency=currency,
            total_refunded=total_refunded,
            refund_ratio=refund_ratio,
            by_reason=by_reason,
            by_method=by_method,
        )

    @staticmethod
    async def trends(
        db: AsyncSession,
        clinic_id: UUID,
        currency: str,
        date_from: date,
        date_to: date,
        granularity: str,
    ) -> PaymentsTrends:
        # Compute bucket starts in Python from raw rows; portable across
        # SQL dialects and avoids dialect-specific date_trunc usage.
        # GitHub #158: base_currency_equivalent, not the native,
        # potentially currency-mixed ``amount`` (CUR-04).
        coll_rows = await db.execute(
            select(Payment.payment_date, Payment.base_currency_equivalent).where(
                Payment.clinic_id == clinic_id,
                Payment.payment_date >= date_from,
                Payment.payment_date <= date_to,
            )
        )
        # GitHub #164: clinic-local window + localize each refund's
        # timestamp before taking its calendar date — a raw UTC
        # ``.date()`` put a refund made near local midnight in the
        # wrong day/period for any clinic not at UTC+00:00. GitHub
        # #158: Refund.amount converted via its own payment's ratio.
        dt_from, dt_to = await _clinic_local_range_utc(db, clinic_id, date_from, date_to)
        refunds_rows = await db.execute(
            select(
                Refund.refunded_at, Refund.amount, Payment.amount, Payment.base_currency_equivalent
            )
            .join(Payment, Payment.id == Refund.payment_id)
            .where(
                Refund.clinic_id == clinic_id,
                Refund.refunded_at >= dt_from,
                Refund.refunded_at < dt_to,
            )
        )
        zone = await clinic_zone_for(db, clinic_id)

        def bucket(d: date) -> date:
            if granularity == "day":
                return d
            if granularity == "week":
                return d - timedelta(days=d.weekday())
            if granularity == "month":
                return d.replace(day=1)
            if granularity == "year":
                return d.replace(month=1, day=1)
            return d

        agg: dict[date, dict[str, Decimal]] = defaultdict(
            lambda: {"collected": Decimal("0"), "refunded": Decimal("0")}
        )
        for dt, amount in coll_rows.all():
            agg[bucket(dt)]["collected"] += amount
        for (
            refunded_at,
            refund_amount,
            payment_amount,
            payment_base_equivalent,
        ) in refunds_rows.all():
            base_amount = (
                refund_amount * (payment_base_equivalent / payment_amount)
                if payment_amount > 0
                else Decimal("0")
            )
            agg[bucket(refunded_at.astimezone(zone).date())]["refunded"] += base_amount

        points = [
            TrendPoint(
                bucket_start=b,
                collected=v["collected"],
                refunded=v["refunded"],
                net=v["collected"] - v["refunded"],
            )
            for b, v in sorted(agg.items())
        ]

        return PaymentsTrends(
            granularity=granularity,  # type: ignore[arg-type]
            currency=currency,
            points=points,
        )
