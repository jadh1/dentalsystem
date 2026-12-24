"""Expenses HTTP surface. Mounts under ``/api/v1/expenses/*``."""

from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.auth.dependencies import ClinicContext, get_clinic_context, require_permission
from app.core.schemas import ApiResponse, PaginatedApiResponse
from app.database import get_db
from app.modules.media.storage import get_storage_backend

from .csv_import import CsvImportError, import_expenses, read_upload_limited, validate_expense_csv
from .receipts import ExpenseReceiptService, ReceiptTooLargeError, UnrecognizedReceiptContentError
from .schemas import (
    ExpenseCorrectionRequest,
    ExpenseCreate,
    ExpenseImportReport,
    ExpenseMonthlyTotal,
    ExpenseReceiptResponse,
    ExpenseResponse,
    ExpenseUpdate,
)
from .service import (
    ExpenseCorrectionConflictError,
    ExpenseImportConflictError,
    ExpenseService,
    SystemGeneratedExpenseError,
)

router = APIRouter()


@router.get("/", response_model=PaginatedApiResponse[ExpenseResponse])
async def list_expenses(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("expenses.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    category: str | None = Query(default=None),
    # Typed as date so asyncpg receives a date and the DB can compare it
    # against the Date column — a str here 500s on
    # ``operator does not exist: date >= character varying``.
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    page: int = Query(default=1, ge=1, le=1_000_000),
    page_size: int = Query(default=20, ge=1, le=100),
) -> PaginatedApiResponse[ExpenseResponse]:
    expenses, total = await ExpenseService.list_expenses(
        db, ctx.clinic_id, category, date_from, date_to, page, page_size
    )
    return PaginatedApiResponse(
        data=[ExpenseResponse.model_validate(e) for e in expenses],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/monthly-totals", response_model=ApiResponse[list[ExpenseMonthlyTotal]])
async def monthly_totals(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("expenses.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    year: int = Query(..., ge=1900, le=2100),
    month: int = Query(..., ge=1, le=12),
) -> ApiResponse[list[ExpenseMonthlyTotal]]:
    totals = await ExpenseService.monthly_totals_by_category(db, ctx.clinic_id, year, month)
    return ApiResponse(data=totals)


@router.post("/", response_model=ApiResponse[ExpenseResponse], status_code=status.HTTP_201_CREATED)
async def create_expense(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("expenses.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    payload: ExpenseCreate,
) -> ApiResponse[ExpenseResponse]:
    expense = await ExpenseService.create_expense(db, ctx.clinic_id, payload, ctx.user_id)
    return ApiResponse(data=ExpenseResponse.model_validate(expense))


@router.post("/import.csv", response_model=ApiResponse[ExpenseImportReport])
async def import_expenses_csv(
    file: Annotated[UploadFile, File()],
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("expenses.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    dry_run: bool = Query(default=True),
    idempotency_key: str | None = Query(default=None, max_length=90),
) -> ApiResponse[ExpenseImportReport]:
    """Import expenses from CSV. Dry-run (default) validates only; with
    ``dry_run=false`` valid rows are created attributed to the caller.

    ``idempotency_key`` (GitHub #192): a retried commit with the same key
    and the same file returns the original rows unchanged; the same key
    with different content is rejected (409) rather than silently
    applied — a genuinely corrected resubmission needs a new key.
    """
    try:
        content = await read_upload_limited(file)
        valid, errors, total = validate_expense_csv(content)
    except CsvImportError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    created = 0
    if not dry_run and valid:
        try:
            expenses = await import_expenses(
                db, ctx.clinic_id, ctx.user_id, valid, idempotency_key=idempotency_key
            )
        except ExpenseImportConflictError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
        created = len(expenses)
    return ApiResponse(
        data=ExpenseImportReport(total=total, valid=len(valid), created=created, errors=errors)
    )


@router.patch("/{expense_id}", response_model=ApiResponse[ExpenseResponse])
async def update_expense(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("expenses.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    expense_id: UUID,
    payload: ExpenseUpdate,
) -> ApiResponse[ExpenseResponse]:
    try:
        expense = await ExpenseService.update_expense(db, ctx.clinic_id, expense_id, payload)
    except SystemGeneratedExpenseError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return ApiResponse(data=ExpenseResponse.model_validate(expense))


@router.post(
    "/{expense_id}/corrections",
    response_model=ApiResponse[ExpenseResponse],
    status_code=status.HTTP_201_CREATED,
)
async def correct_expense(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("expenses.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    expense_id: UUID,
    payload: ExpenseCorrectionRequest,
) -> ApiResponse[ExpenseResponse]:
    """Audited correction (F6 Task 22) — the counterpart to the plain
    ``PATCH`` above, same ``/accounts/{id}/corrections`` shape
    ``treasury`` already established for its own plain-update-vs-audited-
    correction split."""
    changes = payload.model_dump(
        exclude={"reason", "idempotency_key"}, exclude_unset=True, exclude_none=True
    )
    try:
        expense = await ExpenseService.correct_expense(
            db,
            ctx.clinic_id,
            expense_id,
            changes,
            ctx.user_id,
            payload.reason,
            payload.idempotency_key,
        )
    except ExpenseCorrectionConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except SystemGeneratedExpenseError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    return ApiResponse(data=ExpenseResponse.model_validate(expense))


@router.post("/{expense_id}/mark-paid", response_model=ApiResponse[ExpenseResponse])
async def mark_paid(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("expenses.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    expense_id: UUID,
) -> ApiResponse[ExpenseResponse]:
    try:
        expense = await ExpenseService.mark_paid(db, ctx.clinic_id, expense_id)
    except SystemGeneratedExpenseError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return ApiResponse(data=ExpenseResponse.model_validate(expense))


@router.post("/{expense_id}/mark-unpaid", response_model=ApiResponse[ExpenseResponse])
async def mark_unpaid(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("expenses.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    expense_id: UUID,
) -> ApiResponse[ExpenseResponse]:
    """``paid`` → ``unpaid`` — reuses the existing reversal path, see
    ``ExpenseService.paid_to_unpaid``'s own docstring."""
    try:
        expense = await ExpenseService.paid_to_unpaid(db, ctx.clinic_id, expense_id)
    except SystemGeneratedExpenseError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return ApiResponse(data=ExpenseResponse.model_validate(expense))


@router.delete("/{expense_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_expense(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("expenses.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    expense_id: UUID,
) -> None:
    try:
        await ExpenseService.delete_expense(db, ctx.clinic_id, expense_id)
    except SystemGeneratedExpenseError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


def _safe_receipt_filename(name: str | None) -> str:
    """Strip header-breaking characters from a stored filename before it
    ever reaches ``Content-Disposition`` — same small, deliberate
    duplication of ``media.router``'s own private ``_safe_filename``
    (issue #560) rather than importing a leading-underscore name across
    a module boundary; the logic is generic string sanitization, not
    business logic worth a shared cross-module API for."""
    cleaned = "".join(c for c in (name or "") if c.isprintable() and c not in '"\\')
    return cleaned.strip() or "receipt"


@router.post(
    "/{expense_id}/receipts",
    response_model=ApiResponse[ExpenseReceiptResponse],
    status_code=status.HTTP_201_CREATED,
)
async def upload_receipt(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("expenses.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    expense_id: UUID,
    file: Annotated[UploadFile, File()],
) -> ApiResponse[ExpenseReceiptResponse]:
    # Bounded read (cap+1, same idiom as csv_import.read_upload_limited)
    # so an oversized upload is rejected without buffering an
    # arbitrarily large file first — ExpenseReceiptService.upload's own
    # size check (ReceiptTooLargeError) is what actually enforces the
    # real limit against this content.
    content = await file.read(settings.STORAGE_MAX_FILE_SIZE + 1)
    try:
        receipt = await ExpenseReceiptService.upload(
            db,
            ctx.clinic_id,
            expense_id,
            ctx.user_id,
            content,
            file.filename or "receipt",
        )
    except (ReceiptTooLargeError, UnrecognizedReceiptContentError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    return ApiResponse(data=ExpenseReceiptResponse.model_validate(receipt))


@router.get("/{expense_id}/receipts", response_model=ApiResponse[list[ExpenseReceiptResponse]])
async def list_receipts(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("expenses.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    expense_id: UUID,
) -> ApiResponse[list[ExpenseReceiptResponse]]:
    receipts = await ExpenseReceiptService.list_receipts(db, ctx.clinic_id, expense_id)
    return ApiResponse(data=[ExpenseReceiptResponse.model_validate(r) for r in receipts])


@router.get("/{expense_id}/receipts/{receipt_id}/download")
async def download_receipt(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("expenses.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    expense_id: UUID,
    receipt_id: UUID,
) -> Response:
    receipt = await ExpenseReceiptService.get_receipt(db, ctx.clinic_id, receipt_id)
    if receipt.expense_id != expense_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Receipt not found")

    storage = get_storage_backend()
    content = await storage.retrieve(receipt.storage_path)
    headers = {
        "Content-Length": str(len(content)),
        "Content-Disposition": f'attachment; filename="{_safe_receipt_filename(receipt.original_filename)}"',
    }
    return Response(content=content, media_type=receipt.mime_type, headers=headers)
