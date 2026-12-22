"""Patient HTTP surface.

Mounts under ``/api/v1/patients/*``. Permissions live in the
``patients.*`` namespace: ``patients.read`` and ``patients.write``.

Medical history, emergency contact, legal guardian and alerts live in
the ``patients_clinical`` module after Fase B.4.
"""

import json
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.dependencies import ClinicContext, get_clinic_context, require_permission
from app.core.phone import normalize_phone_number_strict
from app.core.schemas import ApiResponse, PaginatedApiResponse
from app.database import get_db

from .csv_import import (
    MAX_CSV_BYTES,
    MAX_XLSX_BYTES,
    CsvImportError,
    find_duplicate_lines,
    import_patients,
    read_upload_limited,
    validate_patient_file,
)
from .location_access import PatientLocationAccessError, PatientLocationAccessService
from .models import Patient, PatientImportLog
from .schemas import (
    PatientCreate,
    PatientExtendedResponse,
    PatientExtendedUpdate,
    PatientImportLogResponse,
    PatientImportReport,
    PatientLocationAccessCreate,
    PatientLocationAccessResponse,
    PatientResponse,
    PatientUpdate,
)
from .service import DuplicatePatientError, PatientService

router = APIRouter()


def _default_country(ctx: ClinicContext) -> str:
    """Same clinic-settings-country fallback ``PatientService`` itself
    uses for normalization/matching — kept consistent so a number this
    router accepts is judged by the identical country ``service.py``
    will later normalize it against."""
    settings = ctx.clinic.settings or {}
    return settings.get("country") or "LB"


def _reject_invalid_phone(phone: str | None, default_country: str) -> None:
    """422 when ``phone`` is nonempty but not a real, validatable number.

    GitHub #139 (DF-138): API-boundary-only — deliberately never applied
    inside ``PatientService.create_patient``/``update_patient`` (those
    stay on the lenient ``normalize_phone_number``, by design, since they
    are also the CSV/XLSX import and leads-conversion paths, where an
    unusual-but-intentional number must never be silently dropped). A
    brand-new write arriving through this router is the one place a
    malformed number — letters, mixed text, multiple ``+`` signs,
    punctuation alone, an incomplete/impossible number — can still be
    caught before it reaches reminders/matching. Empty/omitted phone is
    always allowed through untouched.
    """
    if not phone or not phone.strip():
        return
    if normalize_phone_number_strict(phone, default_country) is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Invalid phone number.",
        )


@router.get("/recent", response_model=ApiResponse[list[PatientResponse]])
async def get_recent_patients(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("patients.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: int = Query(default=8, ge=1, le=20),
) -> ApiResponse[list[PatientResponse]]:
    """Get recent patients (by last visit or creation date)."""
    patients = await PatientService.get_recent_patients(db, ctx.clinic_id, limit)
    return ApiResponse(data=[PatientResponse.model_validate(p) for p in patients])


@router.get("", response_model=PaginatedApiResponse[PatientResponse])
async def list_patients(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("patients.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    search: str | None = Query(default=None, max_length=100),
    page: int = Query(default=1, ge=1, le=1_000_000),
    page_size: int = Query(default=20, ge=1, le=100),
    patient_ids: list[UUID] | None = Query(default=None),
    city: str | None = Query(default=None, max_length=100),
    do_not_contact: bool | None = Query(default=None),
    include_archived: bool = Query(default=False),
    status: list[str] | None = Query(default=None),
    sort: str | None = Query(default=None, max_length=50),
) -> PaginatedApiResponse[PatientResponse]:
    """List patients with optional search + filters.

    ``patient_ids`` is the intersection vector used by cross-module
    filters such as "with debt > 0" (resolved server-side by the
    payments module, then passed in here).
    """
    patients, total = await PatientService.list_patients(
        db,
        ctx.clinic_id,
        search,
        page,
        page_size,
        patient_ids=patient_ids,
        city=city,
        do_not_contact=do_not_contact,
        include_archived=include_archived,
        statuses=status,
        sort=sort,
    )
    return PaginatedApiResponse(
        data=[PatientResponse.model_validate(p) for p in patients],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post(
    "",
    response_model=ApiResponse[PatientResponse],
    status_code=status.HTTP_201_CREATED,
)
async def create_patient(
    data: PatientCreate,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("patients.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    allow_duplicate: bool = Query(default=False),
) -> ApiResponse[PatientResponse]:
    """Create a new patient.

    Raises 409 when ``PatientService.create_patient`` finds a likely
    duplicate (national_id match, email+date_of_birth match, or
    phone+name match — never phone alone) unless the caller explicitly
    confirms with ``?allow_duplicate=true``. The override is gated by
    the same ``patients.write`` permission as the normal create — there
    is no finer-grained permission for "override", by design (see the
    patients module CLAUDE.md). ``created_by_user_id`` is threaded
    through so an override is audited with the real actor via the
    ``patient.created`` event payload.
    """
    _reject_invalid_phone(data.phone, _default_country(ctx))
    try:
        patient = await PatientService.create_patient(
            db,
            ctx.clinic_id,
            data.model_dump(exclude_unset=True),
            allow_duplicate=allow_duplicate,
            created_by_user_id=ctx.user_id,
        )
    except DuplicatePatientError as exc:
        existing = await PatientService.get_patient(db, ctx.clinic_id, exc.match.patient_id)
        existing_label = (
            f"{existing.full_name} (#{existing.patient_number})"
            if existing is not None
            else str(exc.match.patient_id)
        )
        reason_label = {
            "national_id": "national ID",
            "email+date_of_birth": "email and date of birth",
            "phone+name": "name and phone",
        }.get(exc.match.matched_on, exc.match.matched_on)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(f"A patient matching this {reason_label} already exists: {existing_label}."),
        ) from exc
    return ApiResponse(data=PatientResponse.model_validate(patient))


@router.post(
    "/import.csv",
    response_model=ApiResponse[PatientImportReport],
    status_code=status.HTTP_200_OK,
)
async def import_patients_csv(
    file: Annotated[UploadFile, File()],
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("patients.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    dry_run: bool = Query(default=True),
    allow_duplicates: bool = Query(default=False),
    column_mapping: Annotated[str | None, Form()] = None,
) -> ApiResponse[PatientImportReport]:
    """Import patients from CSV. Dry-run (default) validates only (and
    previews duplicates); with ``dry_run=false`` valid rows are created
    and per-row events fire, each through the same duplicate check the
    preview uses — a row is skipped there, per row, not by a pre-filter
    computed ahead of time, so a row that raced a concurrent create
    since the preview still gets caught. Rows matching an existing
    patient (or an earlier row in the same file) are skipped unless
    ``allow_duplicates`` is set. A non-dry-run call (even one that
    creates nothing, e.g. an all-duplicate or all-invalid file) writes
    exactly one ``PatientImportLog`` row, in the same transaction as any
    created patients — see ``PatientImportLog`` in ``models.py``.

    ``column_mapping`` (Task 11) is an optional JSON-encoded form field
    (a flat ``{source_header: target_field}`` object) alongside ``file``
    — multipart requests can't carry a second JSON body, so it rides as
    a form field, parsed here and handed to ``validate_patient_file``
    which validates it before applying it. When the file's headers
    don't resolve to known columns and no mapping was given (or the one
    given still doesn't resolve them), the response carries
    ``detected_headers`` instead of a normal report — nothing is
    validated, previewed for duplicates, or committed in that case.

    Accepts either ``.csv`` or ``.xlsx`` (Task 15) — dispatched by
    filename extension, sharing this same endpoint, mapping contract,
    duplicate review, and suppression logic; only the byte cap differs
    (spreadsheets compress, so ``.xlsx`` gets a larger one)."""
    parsed_mapping: dict[str, str] | None = None
    if column_mapping:
        try:
            parsed_mapping = json.loads(column_mapping)
        except json.JSONDecodeError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="column_mapping must be a JSON object",
            ) from exc
        if not isinstance(parsed_mapping, dict):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="column_mapping must be a JSON object",
            )

    filename = file.filename or ""
    is_xlsx = filename.lower().endswith(".xlsx")
    try:
        content = await read_upload_limited(file, MAX_XLSX_BYTES if is_xlsx else MAX_CSV_BYTES)
        clinic_country = (ctx.clinic.settings or {}).get("country") or "LB"
        valid, errors, total, lines, detected_headers, phone_format_warnings = (
            validate_patient_file(
                content,
                filename=filename,
                clinic_country=clinic_country,
                column_mapping=parsed_mapping,
            )
        )
    except CsvImportError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))

    created = 0
    skipped = 0
    duplicates: list[dict] = []
    if detected_headers is None:
        if dry_run:
            duplicates = await find_duplicate_lines(
                db, ctx.clinic_id, valid, lines, default_country=clinic_country
            )
        else:
            # The created patients and this commit's PatientImportLog row
            # land together or not at all: get_db's own exception handling
            # (app/database.py) already rolls back the whole session on any
            # unhandled error, and main.py's app-level Exception handler
            # already answers a clean 500 — no extra handling needed here.
            if valid:
                patients, skipped = await import_patients(
                    db,
                    ctx.clinic_id,
                    valid,
                    allow_duplicates=allow_duplicates,
                    created_by_user_id=ctx.user_id,
                )
                created = len(patients)
            db.add(
                PatientImportLog(
                    clinic_id=ctx.clinic_id,
                    source="xlsx" if is_xlsx else "csv",
                    total_rows=total,
                    created_count=created,
                    skipped_count=skipped,
                    error_count=len(errors),
                    performed_by_user_id=ctx.user_id,
                )
            )
    return ApiResponse(
        data=PatientImportReport(
            total=total,
            valid=len(valid),
            created=created,
            skipped=skipped,
            errors=errors,
            duplicates=duplicates,
            detected_headers=detected_headers,
            phone_format_warnings=phone_format_warnings,
        )
    )


@router.get(
    "/import.csv/history",
    response_model=PaginatedApiResponse[PatientImportLogResponse],
)
async def get_import_history(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("patients.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    page: int = Query(default=1, ge=1, le=1_000_000),
    page_size: int = Query(default=20, ge=1, le=100),
) -> PaginatedApiResponse[PatientImportLogResponse]:
    """History of CSV/XLSX patient-import commits for this clinic,
    newest first. Dry runs never appear here — only real commits."""
    total = (
        await db.execute(
            select(func.count(PatientImportLog.id)).where(
                PatientImportLog.clinic_id == ctx.clinic_id
            )
        )
    ).scalar() or 0
    result = await db.execute(
        select(PatientImportLog)
        .where(PatientImportLog.clinic_id == ctx.clinic_id)
        .order_by(PatientImportLog.created_at.desc(), PatientImportLog.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    logs = result.scalars().all()
    return PaginatedApiResponse(
        data=[PatientImportLogResponse.model_validate(log) for log in logs],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/{patient_id}", response_model=ApiResponse[PatientResponse])
async def get_patient(
    patient_id: UUID,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("patients.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[PatientResponse]:
    """Get a patient by ID."""
    patient = await PatientService.get_patient(db, ctx.clinic_id, patient_id)
    if not patient:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Patient not found",
        )
    return ApiResponse(data=PatientResponse.model_validate(patient))


@router.put("/{patient_id}", response_model=ApiResponse[PatientResponse])
async def update_patient(
    patient_id: UUID,
    data: PatientUpdate,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("patients.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[PatientResponse]:
    """Update a patient."""
    _reject_invalid_phone(data.phone, _default_country(ctx))
    patient = await PatientService.get_patient(
        db, ctx.clinic_id, patient_id, required_scope="treatment"
    )
    if not patient:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Patient not found",
        )
    patient = await PatientService.update_patient(db, patient, data.model_dump(exclude_unset=True))
    return ApiResponse(data=PatientResponse.model_validate(patient))


@router.delete("/{patient_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_patient(
    patient_id: UUID,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("patients.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    """Soft delete (archive) a patient."""
    patient = await PatientService.get_patient(
        db, ctx.clinic_id, patient_id, required_scope="treatment"
    )
    if not patient:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Patient not found",
        )
    await PatientService.archive_patient(db, patient)


@router.post(
    "/{patient_id}/restore",
    response_model=ApiResponse[PatientResponse],
)
async def restore_patient(
    patient_id: UUID,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("patients.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[PatientResponse]:
    """Restore a soft-archived patient. No-op when already active."""
    patient = await PatientService.get_patient(
        db, ctx.clinic_id, patient_id, required_scope="treatment"
    )
    if not patient:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Patient not found",
        )
    patient = await PatientService.restore_patient(db, patient)
    return ApiResponse(data=PatientResponse.model_validate(patient))


# --- Cross-location access (Phase 4 Batch 3) ----------------------------
#
# Only the patient's *home* clinic may grant/revoke/audit sharing — the
# clinic a grant is issued *to* manages nothing here; it just gains the
# access `PatientService.get_patient` now honours. Enforced by requiring
# `patient.clinic_id == ctx.clinic_id` directly (not merely a successful
# `get_patient` lookup, which a granted clinic would also pass).


async def _patient_in_home_clinic_or_404(
    db: AsyncSession, ctx: ClinicContext, patient_id: UUID
) -> Patient:
    patient = await db.get(Patient, patient_id)
    if patient is None or patient.clinic_id != ctx.clinic_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Patient not found")
    return patient


@router.post(
    "/{patient_id}/location-access",
    response_model=ApiResponse[PatientLocationAccessResponse],
    status_code=status.HTTP_201_CREATED,
)
async def grant_patient_location_access(
    patient_id: UUID,
    data: PatientLocationAccessCreate,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("patients.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[PatientLocationAccessResponse]:
    """Grant another clinic explicit, audited cross-location access to
    this patient. Only the patient's home clinic may grant — never
    inferred, never automatic."""
    await _patient_in_home_clinic_or_404(db, ctx, patient_id)
    try:
        grant = await PatientLocationAccessService.grant(
            db,
            patient_id=patient_id,
            clinic_id=data.clinic_id,
            granted_by_user_id=ctx.user_id,
            scope=data.scope,
        )
    except PatientLocationAccessError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    await db.commit()
    await db.refresh(grant, attribute_names=["clinic"])
    return ApiResponse(data=PatientLocationAccessResponse.model_validate(grant))


@router.delete(
    "/{patient_id}/location-access/{target_clinic_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def revoke_patient_location_access(
    patient_id: UUID,
    target_clinic_id: UUID,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("patients.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    """Revoke a clinic's active grant. A no-op (still 204) when there is
    nothing active to revoke — a repeat click or a benign race, not a
    caller bug.

    The path parameter is deliberately named ``target_clinic_id``, not
    ``clinic_id`` — the latter would collide by name with
    ``get_clinic_context``'s own query-parameter dependency (the
    caller's *own* active clinic), and FastAPI resolves same-named
    path/dependency parameters from the same value. Caught by a real
    end-to-end test, not by inspection: the collision silently resolved
    ``ctx`` against the *target* clinic instead of the caller's own,
    turning a legitimate revoke into a 403 "you don't administer that
    clinic."
    """
    await _patient_in_home_clinic_or_404(db, ctx, patient_id)
    await PatientLocationAccessService.revoke(
        db, patient_id=patient_id, clinic_id=target_clinic_id, revoked_by_user_id=ctx.user_id
    )
    await db.commit()


@router.get(
    "/{patient_id}/location-access",
    response_model=ApiResponse[list[PatientLocationAccessResponse]],
)
async def list_patient_location_access(
    patient_id: UUID,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("patients.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    include_revoked: bool = Query(default=False),
) -> ApiResponse[list[PatientLocationAccessResponse]]:
    """Full grant history for this patient (the audit trail — rows are
    never deleted, only revoked) or just the active grants. Only the
    home clinic sees this; a granted clinic gets the patient, not the
    audit log of who else has access."""
    await _patient_in_home_clinic_or_404(db, ctx, patient_id)
    grants = await PatientLocationAccessService.list_grants(
        db, patient_id=patient_id, active_only=not include_revoked
    )
    return ApiResponse(data=[PatientLocationAccessResponse.model_validate(g) for g in grants])


# --- Extended info ------------------------------------------------------


@router.get("/{patient_id}/extended", response_model=ApiResponse[PatientExtendedResponse])
async def get_patient_extended(
    patient_id: UUID,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("patients.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[PatientExtendedResponse]:
    """Get patient with extended identity/demographics info."""
    patient = await PatientService.get_patient(db, ctx.clinic_id, patient_id)
    if not patient:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Patient not found",
        )
    return ApiResponse(data=PatientExtendedResponse.model_validate(patient))


@router.put("/{patient_id}/extended", response_model=ApiResponse[PatientExtendedResponse])
async def update_patient_extended(
    patient_id: UUID,
    data: PatientExtendedUpdate,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("patients.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[PatientExtendedResponse]:
    """Update patient with extended demographic fields."""
    _reject_invalid_phone(data.phone, _default_country(ctx))
    patient = await PatientService.get_patient(db, ctx.clinic_id, patient_id)
    if not patient:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Patient not found",
        )
    patient = await PatientService.update_patient(db, patient, data.model_dump(exclude_unset=True))
    return ApiResponse(data=PatientExtendedResponse.model_validate(patient))
