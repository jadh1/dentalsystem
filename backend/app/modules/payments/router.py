"""Payments module FastAPI router.

Endpoints under ``/api/v1/payments/``. Reports are nested under
``/api/v1/payments/reports/*`` so the module owns both the operational
and analytic surfaces — consistent with the design that payment KPIs
should not be cross-joined against invoice data.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.dependencies import ClinicContext, get_clinic_context, require_permission
from app.core.schemas import ApiResponse, PaginatedApiResponse
from app.core.utils.currency import effective_currency
from app.database import get_db

from .schemas import (
    AgingBuckets,
    AllocationResponse,
    BudgetIdsRequest,
    BudgetSummariesByIds,
    FilterIdsResponse,
    MethodBreakdown,
    MixedCurrencyCheckoutCreate,
    MixedCurrencyCheckoutResponse,
    PatientIdsRequest,
    PatientLedger,
    PatientSummariesByIds,
    PaymentCreate,
    PaymentReallocate,
    PaymentResponse,
    PaymentsSummary,
    PaymentsTrends,
    ProfessionalBreakdown,
    RefundCreate,
    RefundResponse,
    RefundsReport,
    StagedCollectionCreate,
    StagedCollectionResponse,
)
from .service import (
    LedgerService,
    PaymentReadService,
    PaymentReportsService,
    PaymentService,
)
from .staged_collection import cancel as cancel_staged_collection
from .staged_collection import claim as claim_staged_collection
from .staged_collection import list_staged_collections
from .workflow import (
    PaymentWorkflowError,
    reallocate_payment,
    record_mixed_currency_checkout,
    record_payment,
    refund_payment,
)

router = APIRouter()


def _bad_request(exc: Exception) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))


def _resolve_receipt_locale(explicit_locale: str | None, clinic) -> str:
    """GitHub #63 (DF-62): an explicit ``?locale=`` always wins; otherwise
    fall back to the clinic's own ``communication_language`` setting —
    the same source ``notifications.service.resolve_clinic_communication_
    locale`` reads for the emailed copy of this same receipt (payments
    cannot import that notifications-owned helper directly, ADR 0010/
    0003, but the logic is one dict lookup once the ``Clinic`` row is
    already loaded). Falls back to "en" when neither is set, matching
    ``DEFAULT_COMMUNICATION_LOCALE`` elsewhere (corrected 2026-12-19 —
    was "es"; a clinic with no setting at all used to get a Spanish
    receipt but an English-or-whatever-else emailed copy, the exact
    two-paths-diverge bug this ticket was filed against, just moved to
    a different pair of locales)."""
    if explicit_locale:
        return explicit_locale
    if clinic is not None and clinic.settings:
        lang = clinic.settings.get("communication_language")
        if lang:
            return lang
    return "en"


# --- Payments ---------------------------------------------------------


@router.get("", response_model=PaginatedApiResponse[PaymentResponse])
async def list_payments(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("payments.record.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    page: int = Query(default=1, ge=1, le=1_000_000),
    page_size: int = Query(default=20, ge=1, le=100),
    date_from: date | None = None,
    date_to: date | None = None,
    method: str | None = None,
    patient_id: UUID | None = None,
    has_refunds: bool | None = Query(default=None),
    has_unallocated: bool | None = Query(default=None),
    amount_min: Decimal | None = Query(default=None, ge=Decimal("0")),
    amount_max: Decimal | None = Query(default=None, ge=Decimal("0")),
    sort: str | None = Query(default=None, max_length=50),
) -> PaginatedApiResponse[PaymentResponse]:
    items, total = await PaymentService.list(
        db,
        ctx.clinic_id,
        date_from=date_from,
        date_to=date_to,
        method=method,
        patient_id=patient_id,
        page=page,
        page_size=page_size,
        has_refunds=has_refunds,
        has_unallocated=has_unallocated,
        amount_min=amount_min,
        amount_max=amount_max,
        sort=sort,
    )
    return PaginatedApiResponse(
        data=[PaymentResponse.from_model(p) for p in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post("", response_model=ApiResponse[PaymentResponse], status_code=201)
async def create_payment(
    payload: PaymentCreate,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("payments.record.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[PaymentResponse]:
    try:
        payment = await record_payment(
            db,
            clinic_id=ctx.clinic_id,
            # CUR-04: currency is validated against the organization's
            # base/secondary pair in record_payment regardless of whether
            # it was explicit or resolved from effective_currency() here -
            # a clinic's own currency override (set independently of this
            # request) can legitimately already be the organization's
            # secondary currency, so gating organization_id on whether the
            # *client* happened to pass a currency (GitHub #157) silently
            # skipped FX conversion for that case: _resolve_currency_
            # conversion treats organization_id=None as "no conversion,
            # base_currency_equivalent == amount", so an omitted-currency
            # LBP payment under a USD organization was recorded as if its
            # raw LBP amount were already USD. organization_id=None still
            # correctly preserves pre-CUR-04 behavior for a clinic with no
            # resolvable organization at all (see that function's own
            # docstring) - passing it unconditionally only ever adds the
            # conversion this payment's real currency actually needs.
            currency=payload.currency or effective_currency(ctx.clinic),
            organization_id=ctx.organization_id,
            patient_id=payload.patient_id,
            amount=payload.amount,
            method=payload.method,
            payment_date=payload.payment_date,
            recorded_by=ctx.user_id,
            allocations=[a.model_dump() for a in payload.allocations],
            reference=payload.reference,
            notes=payload.notes,
            idempotency_key=payload.idempotency_key,
            pending_collection_id=payload.pending_collection_id,
        )
    except PaymentWorkflowError as exc:
        raise _bad_request(exc)

    fresh = await PaymentService.get(db, ctx.clinic_id, payment.id)
    if fresh is None:  # pragma: no cover - defensive
        raise HTTPException(status_code=500, detail="Payment vanished after create")
    return ApiResponse(data=PaymentResponse.from_model(fresh))


# --- Staged collections (F6 Task 16) -----------------------------------


@router.post(
    "/staged-collections", response_model=ApiResponse[StagedCollectionResponse], status_code=201
)
async def create_staged_collection(
    payload: StagedCollectionCreate,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("payments.record.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[StagedCollectionResponse]:
    """Claim a bank_transfer/direct_debit collection as pending. Confirm
    it later via ``POST /`` (``PaymentCreate.pending_collection_id``) once
    the money is actually verified received, or abandon it via
    ``POST /staged-collections/{id}/cancel``."""
    try:
        staged = await claim_staged_collection(
            db,
            clinic_id=ctx.clinic_id,
            patient_id=payload.patient_id,
            method=payload.method,
            amount=payload.amount,
            currency=payload.currency or effective_currency(ctx.clinic),
            allocations=[a.model_dump() for a in payload.allocations],
            claimed_by=ctx.user_id,
            idempotency_key=payload.idempotency_key,
        )
    except PaymentWorkflowError as exc:
        raise _bad_request(exc)
    return ApiResponse(data=StagedCollectionResponse.from_model(staged))


@router.get(
    "/staged-collections",
    response_model=PaginatedApiResponse[StagedCollectionResponse],
)
async def list_staged_collections_endpoint(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("payments.record.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    page: int = Query(default=1, ge=1, le=1_000_000),
    page_size: int = Query(default=20, ge=1, le=100),
    status_filter: str | None = Query(default=None, alias="status"),
    method: str | None = Query(default=None),
    patient_id: UUID | None = None,
) -> PaginatedApiResponse[StagedCollectionResponse]:
    """F6 Task 32. Must stay registered before ``GET /{payment_id}``
    below — a static-prefix route registered after a dynamic one with
    the same first path segment never gets reached (payments/CLAUDE.md's
    own documented routing gotcha, #164). ``status_filter`` is aliased
    to the wire name ``status`` (the natural query-param name) without
    shadowing this file's own `from fastapi import ... status` import."""
    items, total = await list_staged_collections(
        db,
        ctx.clinic_id,
        status_filter=status_filter,
        method=method,
        patient_id=patient_id,
        page=page,
        page_size=page_size,
    )
    return PaginatedApiResponse(
        data=[StagedCollectionResponse.from_model(i, include_patient=True) for i in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post(
    "/staged-collections/{staged_id}/cancel",
    response_model=ApiResponse[StagedCollectionResponse],
)
async def cancel_staged_collection_endpoint(
    staged_id: UUID,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("payments.record.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[StagedCollectionResponse]:
    try:
        staged = await cancel_staged_collection(
            db,
            clinic_id=ctx.clinic_id,
            staged_id=staged_id,
            cancelled_by=ctx.user_id,
        )
    except PaymentWorkflowError as exc:
        raise _bad_request(exc)
    return ApiResponse(data=StagedCollectionResponse.from_model(staged))


@router.post(
    "/checkout", response_model=ApiResponse[MixedCurrencyCheckoutResponse], status_code=201
)
async def create_mixed_currency_checkout(
    payload: MixedCurrencyCheckoutCreate,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("payments.record.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[MixedCurrencyCheckoutResponse]:
    """§11 (financial architecture program F4): one Collect Payment action
    spanning more than one currency/method portion, e.g. $50 USD cash +
    4,000,000 LBP cash for one charge."""
    try:
        payments = await record_mixed_currency_checkout(
            db,
            clinic_id=ctx.clinic_id,
            organization_id=ctx.organization_id,
            patient_id=payload.patient_id,
            recorded_by=ctx.user_id,
            portions=[
                {**p.model_dump(), "payment_date": payload.payment_date} for p in payload.portions
            ],
            idempotency_key=payload.idempotency_key,
        )
    except PaymentWorkflowError as exc:
        raise _bad_request(exc)

    fresh_payments = []
    for payment in payments:
        fresh = await PaymentService.get(db, ctx.clinic_id, payment.id)
        if fresh is None:  # pragma: no cover - defensive
            raise HTTPException(status_code=500, detail="Payment vanished after create")
        fresh_payments.append(fresh)

    return ApiResponse(
        data=MixedCurrencyCheckoutResponse(
            collection_batch_id=fresh_payments[0].collection_batch_id,
            payments=[PaymentResponse.from_model(p) for p in fresh_payments],
        )
    )


@router.get("/{payment_id}", response_model=ApiResponse[PaymentResponse])
async def get_payment(
    payment_id: UUID,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("payments.record.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[PaymentResponse]:
    payment = await PaymentService.get(db, ctx.clinic_id, payment_id)
    if payment is None:
        raise HTTPException(status_code=404, detail="Payment not found")
    return ApiResponse(data=PaymentResponse.from_model(payment))


@router.get("/{payment_id}/receipt")
async def download_payment_receipt(
    payment_id: UUID,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("payments.record.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    locale: str | None = Query(default=None, pattern="^[a-z]{2}$"),
) -> Response:
    """GAP-01 (financial architecture program F5): download a plain
    proof-of-payment receipt. Not a fiscal document — see
    ``receipt.PaymentReceiptService``'s own docstring.

    GitHub #63 (DF-62): a downloaded receipt used to always default to
    Spanish regardless of the clinic's own language, while the emailed
    copy (``notifications.handlers``) already resolved the clinic's
    communication locale — the same payment could render two different
    languages depending on which path produced it. ``locale`` is now
    optional; when omitted it falls back to the clinic's own
    ``communication_language`` setting, same source
    ``resolve_clinic_communication_locale`` reads (payments cannot
    import that notifications-owned helper — ADR 0010/0003 — but the
    ``Clinic`` row is already loaded here, so no duplicate query is
    needed). An explicit ``?locale=`` query param still overrides it.
    """
    from app.core.auth.models import Clinic
    from app.modules.patients.models import Patient

    from .receipt import PaymentReceiptService

    payment = await PaymentService.get(db, ctx.clinic_id, payment_id)
    if payment is None:
        raise HTTPException(status_code=404, detail="Payment not found")

    clinic = await db.get(Clinic, ctx.clinic_id)
    patient = await db.get(Patient, payment.patient_id)

    resolved_locale = _resolve_receipt_locale(locale, clinic)

    pdf_bytes = await PaymentReceiptService.generate_pdf(
        payment, clinic, patient, locale=resolved_locale
    )
    filename = f"receipt_{str(payment.id)[:8]}.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/{payment_id}/reallocate", response_model=ApiResponse[PaymentResponse])
async def reallocate(
    payment_id: UUID,
    payload: PaymentReallocate,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("payments.record.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[PaymentResponse]:
    payment = await PaymentService.get(db, ctx.clinic_id, payment_id)
    if payment is None:
        raise HTTPException(status_code=404, detail="Payment not found")
    try:
        await reallocate_payment(
            db,
            clinic_id=ctx.clinic_id,
            payment=payment,
            new_allocations=[a.model_dump() for a in payload.allocations],
            changed_by=ctx.user_id,
        )
    except PaymentWorkflowError as exc:
        raise _bad_request(exc)

    fresh = await PaymentService.get(db, ctx.clinic_id, payment_id)
    return ApiResponse(data=PaymentResponse.from_model(fresh))


# --- Refunds ----------------------------------------------------------


# GitHub finding (incidental, caught while verifying #164): this static
# "/reports/refunds" route must be registered *before* the dynamic
# "/{payment_id}/refunds" routes below — Starlette matches routes in
# registration order, and a bare single-segment "{payment_id}" greedily
# matches the literal "reports" segment too. With this route declared
# after the dynamic ones (its original position, further down this
# file), ``GET /payments/reports/refunds`` always 404/422'd — it
# structurally matched "/{payment_id}/refunds" first, with
# payment_id="reports", which then failed UUID parsing — so this
# endpoint has never actually been reachable. Caught via a live HTTP
# test, not by inspection. See ``tests/modules/payments/
# test_clinic_local_day_reports.py`` for the regression coverage.
@router.get("/reports/refunds", response_model=ApiResponse[RefundsReport])
async def reports_refunds(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("payments.reports.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    date_from: date = Query(...),
    date_to: date = Query(...),
) -> ApiResponse[RefundsReport]:
    data = await PaymentReportsService.refunds_report(
        db, ctx.clinic_id, effective_currency(ctx.clinic), date_from, date_to
    )
    return ApiResponse(data=data)


@router.get("/{payment_id}/refunds", response_model=ApiResponse[list[RefundResponse]])
async def list_refunds(
    payment_id: UUID,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("payments.record.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[list[RefundResponse]]:
    payment = await PaymentService.get(db, ctx.clinic_id, payment_id)
    if payment is None:
        raise HTTPException(status_code=404, detail="Payment not found")
    return ApiResponse(data=[RefundResponse.model_validate(r) for r in payment.refunds])


@router.post("/{payment_id}/refunds", response_model=ApiResponse[RefundResponse], status_code=201)
async def create_refund(
    payment_id: UUID,
    payload: RefundCreate,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("payments.record.refund"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[RefundResponse]:
    payment = await PaymentService.get(db, ctx.clinic_id, payment_id)
    if payment is None:
        raise HTTPException(status_code=404, detail="Payment not found")
    try:
        refund = await refund_payment(
            db,
            clinic_id=ctx.clinic_id,
            payment=payment,
            amount=payload.amount,
            method=payload.method,
            reason_code=payload.reason_code,
            reason_note=payload.reason_note,
            refunded_by=ctx.user_id,
        )
    except PaymentWorkflowError as exc:
        raise _bad_request(exc)
    return ApiResponse(data=RefundResponse.model_validate(refund))


# --- Ledger / per-budget ---------------------------------------------


@router.get("/patients/{patient_id}/ledger", response_model=ApiResponse[PatientLedger])
async def patient_ledger(
    patient_id: UUID,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("payments.record.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[PatientLedger]:
    ledger = await LedgerService.get_patient_ledger(
        db, ctx.clinic_id, patient_id, currency=effective_currency(ctx.clinic)
    )
    return ApiResponse(data=ledger)


@router.get(
    "/patients/{patient_id}/pending-charges",
    response_model=ApiResponse[list[dict]],
)
async def patient_pending_charges(
    patient_id: UUID,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("payments.record.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[list[dict]]:
    """Earned entries not yet covered by net payments (FIFO virtual)."""
    pending = await LedgerService.compute_pending_charges(db, ctx.clinic_id, patient_id)
    return ApiResponse(data=pending)


@router.get(
    "/budgets/{budget_id}/allocations",
    response_model=ApiResponse[list[AllocationResponse]],
)
async def allocations_for_budget(
    budget_id: UUID,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("payments.record.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[list[AllocationResponse]]:
    rows = await PaymentReadService.get_allocations_for_budget(db, ctx.clinic_id, budget_id)
    return ApiResponse(data=[AllocationResponse.from_model(r) for r in rows])


# --- Cross-module summary + filter endpoints --------------------------
#
# Power the /budgets and /patients list pages (other modules) without
# forcing those modules to depend on payments. The contract lives in
# docs/technical/payments/cross-module-summaries.md.


@router.post(
    "/summary/by-budgets",
    response_model=ApiResponse[BudgetSummariesByIds],
)
async def summary_by_budgets(
    payload: BudgetIdsRequest,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("payments.record.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[BudgetSummariesByIds]:
    """Bulk per-budget collected/pending/payment_status.

    Cap 100 ids — sized for one page of a list. Off-books safe: never
    touches invoice totals.
    """
    summaries = await PaymentReadService.summaries_by_budgets(db, ctx.clinic_id, payload.budget_ids)
    return ApiResponse(data=BudgetSummariesByIds(summaries=summaries))


@router.post(
    "/summary/by-patients",
    response_model=ApiResponse[PatientSummariesByIds],
)
async def summary_by_patients(
    payload: PatientIdsRequest,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("payments.record.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[PatientSummariesByIds]:
    """Bulk per-patient total_paid/debt/on_account_balance.

    Cap 100 ids. debt is computed strictly from earned − net_paid (off
    -books safe).
    """
    summaries = await PaymentReadService.summaries_by_patients(
        db, ctx.clinic_id, payload.patient_ids
    )
    return ApiResponse(data=PatientSummariesByIds(summaries=summaries))


@router.get(
    "/filters/budgets-by-status",
    response_model=ApiResponse[FilterIdsResponse],
)
async def filter_budgets_by_status(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("payments.record.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    status: list[Literal["unpaid", "partial", "paid"]] = Query(..., min_length=1),
    patient_id: UUID | None = Query(default=None),
    assigned_professional_id: UUID | None = Query(default=None),
) -> ApiResponse[FilterIdsResponse]:
    """Return the clinic's budget ids whose payment status matches.

    Used by the /budgets page to intersect with its native list when
    the "Cobro" filter is active. Cap 1000 ids — frontend shows a
    toast when ``truncated=true``.
    """
    ids, truncated = await PaymentReadService.budget_ids_by_payment_status(
        db,
        ctx.clinic_id,
        list(status),
        patient_id=patient_id,
        assigned_professional_id=assigned_professional_id,
    )
    return ApiResponse(data=FilterIdsResponse(budget_ids=ids, truncated=truncated))


@router.get(
    "/filters/patients-with-debt",
    response_model=ApiResponse[FilterIdsResponse],
)
async def filter_patients_with_debt(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("payments.record.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    min_debt: Decimal = Query(default=Decimal("0.01"), ge=Decimal("0")),
) -> ApiResponse[FilterIdsResponse]:
    """Return the clinic's patient ids with debt >= ``min_debt``.

    Used by the /patients page when the "Con deuda" filter is active.
    Cap 1000 ids. Off-books safe: debt = earned − net_paid.
    """
    ids, truncated = await PaymentReadService.patient_ids_with_debt(
        db, ctx.clinic_id, min_debt=min_debt
    )
    return ApiResponse(data=FilterIdsResponse(patient_ids=ids, truncated=truncated))


# --- Reports ----------------------------------------------------------


@router.get("/reports/summary", response_model=ApiResponse[PaymentsSummary])
async def reports_summary(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("payments.reports.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    date_from: date = Query(...),
    date_to: date = Query(...),
) -> ApiResponse[PaymentsSummary]:
    data = await PaymentReportsService.summary(
        db, ctx.clinic_id, effective_currency(ctx.clinic), date_from, date_to
    )
    return ApiResponse(data=data)


@router.get("/reports/by-method", response_model=ApiResponse[list[MethodBreakdown]])
async def reports_by_method(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("payments.reports.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    date_from: date = Query(...),
    date_to: date = Query(...),
) -> ApiResponse[list[MethodBreakdown]]:
    data = await PaymentReportsService.by_method(db, ctx.clinic_id, date_from, date_to)
    return ApiResponse(data=data)


@router.get("/reports/by-professional", response_model=ApiResponse[list[ProfessionalBreakdown]])
async def reports_by_professional(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("payments.reports.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    date_from: date = Query(...),
    date_to: date = Query(...),
) -> ApiResponse[list[ProfessionalBreakdown]]:
    data = await PaymentReportsService.by_professional(db, ctx.clinic_id, date_from, date_to)
    return ApiResponse(data=data)


@router.get("/reports/aging-receivables", response_model=ApiResponse[AgingBuckets])
async def reports_aging(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("payments.reports.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[AgingBuckets]:
    data = await PaymentReportsService.aging_receivables(
        db, ctx.clinic_id, effective_currency(ctx.clinic)
    )
    return ApiResponse(data=data)


@router.get("/reports/trends", response_model=ApiResponse[PaymentsTrends])
async def reports_trends(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("payments.reports.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    date_from: date = Query(...),
    date_to: date = Query(...),
    granularity: Literal["day", "week", "month", "year"] = "month",
) -> ApiResponse[PaymentsTrends]:
    data = await PaymentReportsService.trends(
        db, ctx.clinic_id, effective_currency(ctx.clinic), date_from, date_to, granularity
    )
    return ApiResponse(data=data)
