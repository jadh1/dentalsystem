"""HTTP surface for treasury.

Mounted under ``/api/v1/treasury/*``. Admin-only (money balances keep
the payroll-grade blast radius until clinics widen grants via roles).
"""

from decimal import Decimal
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.dependencies import ClinicContext, get_clinic_context, require_permission
from app.core.schemas import ApiResponse
from app.database import get_db

from .models import TreasuryAccount
from .reconciliation import ReconciliationConflictError, ReconciliationService
from .routing import METHOD_TO_KIND, list_eligible_accounts
from .schemas import (
    AccountCreate,
    AccountResponse,
    AccountUpdate,
    CorrectionRequest,
    EntryResponse,
    ReconciliationReportResponse,
    ReconciliationResolutionResponse,
    ReconciliationResolveRequest,
    SettlementConfirmRequest,
    SettlementResponse,
    SettlementReversalResponse,
    SettlementReverseRequest,
    StatementPageResponse,
    TransferRequest,
)
from .service import TreasuryIdempotencyConflictError, TreasuryService
from .settlement import SettlementFullyConsumedError, SettlementService

router = APIRouter()


async def _ensure_account(db: AsyncSession, clinic_id: UUID, account_id: UUID):
    row = await TreasuryService.get_account(db, clinic_id, account_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found")
    return row


async def _with_balance(
    db: AsyncSession, row: TreasuryAccount, balances: dict | None = None
) -> AccountResponse:
    if balances is None:
        balance = await TreasuryService.balance(db, row)
    else:
        balance = balances.get(row.id, row.opening_balance or Decimal("0"))
    return AccountResponse(
        id=row.id,
        name=row.name,
        kind=row.kind,
        opening_balance=row.opening_balance,
        is_active=row.is_active,
        balance=balance,
        currency=row.currency,
        is_default=row.is_default,
    )


# --- Accounts ------------------------------------------------------------


@router.get("/accounts", response_model=ApiResponse[list[AccountResponse]])
async def list_accounts(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("treasury.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[list[AccountResponse]]:
    rows = await TreasuryService.list_accounts(db, ctx.clinic_id)
    balances = await TreasuryService.balances(db, ctx.clinic_id)
    return ApiResponse(data=[await _with_balance(db, r, balances) for r in rows])


@router.get("/accounts/eligible", response_model=ApiResponse[list[AccountResponse]])
async def eligible_accounts(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("treasury.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    method: str = Query(...),
    currency: str = Query(..., min_length=3, max_length=3),
) -> ApiResponse[list[AccountResponse]]:
    """Task 11 (F6): active accounts eligible to receive a payment of
    this ``method``/``currency``, via the same ``AccountRoutingService``
    (``routing.list_eligible_accounts``) that automatic routing itself
    uses — not a second, parallel query.
    """
    kind = METHOD_TO_KIND.get(method)
    if kind is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Unknown payment method: {method!r}",
        )
    rows = await list_eligible_accounts(db, ctx.clinic_id, kind, currency)
    balances = await TreasuryService.balances(db, ctx.clinic_id)
    return ApiResponse(data=[await _with_balance(db, r, balances) for r in rows])


@router.post(
    "/accounts",
    response_model=ApiResponse[AccountResponse],
    status_code=status.HTTP_201_CREATED,
)
async def create_account(
    data: AccountCreate,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("treasury.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[AccountResponse]:
    row = await TreasuryService.create_account(db, ctx.clinic_id, data.model_dump())
    await db.commit()
    await db.refresh(row)
    return ApiResponse(data=await _with_balance(db, row))


@router.patch("/accounts/{account_id}", response_model=ApiResponse[AccountResponse])
async def update_account(
    account_id: UUID,
    data: AccountUpdate,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("treasury.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[AccountResponse]:
    row = await _ensure_account(db, ctx.clinic_id, account_id)
    row = await TreasuryService.update_account(db, row, data.model_dump(exclude_unset=True))
    await db.commit()
    await db.refresh(row)
    return ApiResponse(data=await _with_balance(db, row))


@router.patch(
    "/accounts/{account_id}/set-default",
    response_model=ApiResponse[AccountResponse],
)
async def set_default_account(
    account_id: UUID,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("treasury.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[AccountResponse]:
    row = await TreasuryService.set_default_account(db, ctx.clinic_id, account_id)
    await db.commit()
    await db.refresh(row)
    return ApiResponse(data=await _with_balance(db, row))


@router.delete("/accounts/{account_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_account(
    account_id: UUID,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("treasury.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    row = await _ensure_account(db, ctx.clinic_id, account_id)
    await TreasuryService.delete_account(db, row)
    await db.commit()


@router.get(
    "/accounts/{account_id}/entries",
    response_model=ApiResponse[StatementPageResponse],
)
async def account_statement(
    account_id: UUID,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("treasury.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: int = Query(default=100, ge=1, le=500),
    before_id: UUID | None = Query(default=None),
) -> ApiResponse[StatementPageResponse]:
    """GitHub #197: ``before_id`` (the id of the oldest entry already
    seen) pages further back in history — the 500-row cap on a single
    page is unchanged, but is no longer the end of what's retrievable.
    """
    await _ensure_account(db, ctx.clinic_id, account_id)
    rows, has_more = await TreasuryService.statement(
        db, ctx.clinic_id, account_id, limit, before_id=before_id
    )
    return ApiResponse(
        data=StatementPageResponse(
            entries=[EntryResponse.model_validate(r) for r in rows], has_more=has_more
        )
    )


# --- Movements -------------------------------------------------------------


@router.post(
    "/transfers",
    response_model=ApiResponse[list[EntryResponse]],
    status_code=status.HTTP_201_CREATED,
)
async def transfer(
    data: TransferRequest,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("treasury.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[list[EntryResponse]]:
    src = await _ensure_account(db, ctx.clinic_id, data.from_account_id)
    dst = await _ensure_account(db, ctx.clinic_id, data.to_account_id)
    try:
        legs = await TreasuryService.transfer(
            db,
            ctx.clinic_id,
            src,
            dst,
            data.amount,
            data.memo,
            data.at,
            created_by=ctx.user_id,
            idempotency_key=data.idempotency_key,
            fx_rate=data.fx_rate,
        )
    except TreasuryIdempotencyConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    await db.commit()
    for leg in legs:
        await db.refresh(leg)
    return ApiResponse(data=[EntryResponse.model_validate(r) for r in legs])


@router.post(
    "/accounts/{account_id}/corrections",
    response_model=ApiResponse[EntryResponse],
    status_code=status.HTTP_201_CREATED,
)
async def correct(
    account_id: UUID,
    data: CorrectionRequest,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("treasury.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[EntryResponse]:
    row = await _ensure_account(db, ctx.clinic_id, account_id)
    try:
        entry = await TreasuryService.correct(
            db,
            ctx.clinic_id,
            row,
            data.amount,
            data.direction,
            data.memo,
            data.at,
            created_by=ctx.user_id,
            idempotency_key=data.idempotency_key,
        )
    except TreasuryIdempotencyConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    await db.commit()
    await db.refresh(entry)
    return ApiResponse(data=EntryResponse.model_validate(entry))


# --- Settlements (F6 Task 19) ----------------------------------------------


@router.get("/settlements", response_model=ApiResponse[list[SettlementResponse]])
async def list_settlements(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("treasury.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[list[SettlementResponse]]:
    rows = await SettlementService.list_settlements(db, ctx.clinic_id)
    return ApiResponse(data=[SettlementResponse.model_validate(r) for r in rows])


@router.post(
    "/settlements",
    response_model=ApiResponse[SettlementResponse],
    status_code=status.HTTP_201_CREATED,
)
async def confirm_settlement(
    data: SettlementConfirmRequest,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("treasury.confirm"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[SettlementResponse]:
    try:
        settlement = await SettlementService.confirm_settlement(
            db,
            ctx.clinic_id,
            data.idempotency_key,
            data.card_clearing_account_id,
            data.bank_account_id,
            [(s.source_entry_id, s.amount) for s in data.selections],
            data.fee_amount,
            confirmed_by=ctx.user_id,
        )
    except TreasuryIdempotencyConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    await db.commit()
    await db.refresh(settlement)
    return ApiResponse(data=SettlementResponse.model_validate(settlement))


@router.post(
    "/settlements/{settlement_id}/reverse",
    response_model=ApiResponse[SettlementReversalResponse],
    status_code=status.HTTP_201_CREATED,
)
async def reverse_settlement(
    settlement_id: UUID,
    data: SettlementReverseRequest,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("treasury.reverse"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[SettlementReversalResponse]:
    try:
        result = await SettlementService.reverse_settlement(
            db,
            ctx.clinic_id,
            settlement_id,
            reversal_idempotency_key=data.reversal_idempotency_key,
            reversal_type=data.reversal_type,
            reason=data.reason,
            reversed_by=ctx.user_id,
            fee_was_incurred=data.fee_was_incurred,
            fee_waived_amount=data.fee_waived_amount,
        )
    except TreasuryIdempotencyConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except SettlementFullyConsumedError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    await db.commit()
    await db.refresh(result.settlement)
    return ApiResponse(
        data=SettlementReversalResponse(
            settlement=SettlementResponse.model_validate(result.settlement),
            reopened_amount=result.reopened_amount,
            fee_reversed=result.fee_reversed,
            partial=result.partial,
            blocking_refund_ids=result.blocking_refund_ids,
        )
    )


# --- Reconciliation (F6 Tasks 28/29) ---------------------------------------


def _report_response(report) -> ReconciliationReportResponse:  # noqa: ANN001
    return ReconciliationReportResponse(
        clinic_id=report.clinic_id,
        currency_mismatch_evidence=report.currency_mismatch_evidence,
        manual_entries=[EntryResponse.model_validate(e) for e in report.manual_entries],
        unposted_payments=report.unposted_payments,
        unposted_refunds=report.unposted_refunds,
        unposted_expenses=report.unposted_expenses,
        defects=report.defects,
    )


@router.get(
    "/reconciliation/plan",
    response_model=ApiResponse[ReconciliationReportResponse],
)
async def plan_reconciliation(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("treasury.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[ReconciliationReportResponse]:
    report = await ReconciliationService.plan_activation(db, ctx.clinic_id)
    return ApiResponse(data=_report_response(report))


@router.post(
    "/reconciliation/apply",
    response_model=ApiResponse[list[ReconciliationResolutionResponse]],
)
async def apply_reconciliation_backfill(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("treasury.confirm"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[list[ReconciliationResolutionResponse]]:
    resolutions = await ReconciliationService.apply_safe_backfill(db, ctx.clinic_id, ctx.user_id)
    await db.commit()
    return ApiResponse(
        data=[ReconciliationResolutionResponse.model_validate(r) for r in resolutions]
    )


@router.post(
    "/reconciliation/resolve",
    response_model=ApiResponse[ReconciliationResolutionResponse],
    status_code=status.HTTP_201_CREATED,
)
async def resolve_reconciliation_item(
    data: ReconciliationResolveRequest,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("treasury.confirm"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[ReconciliationResolutionResponse]:
    try:
        resolution = await ReconciliationService.resolve(
            db,
            ctx.clinic_id,
            data.item_type,
            data.item_id,
            data.resolution_type,
            data.reason,
            data.idempotency_key,
            ctx.user_id,
        )
    except ReconciliationConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    await db.commit()
    return ApiResponse(data=ReconciliationResolutionResponse.model_validate(resolution))
