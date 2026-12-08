"""Pydantic schemas for the patients module.

After Fase B.4 this module only owns patient identity + demographics +
billing. Medical history, emergency contact, legal guardian and alert
shapes live in ``app.modules.patients_clinical.schemas``.
"""

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import AliasPath, BaseModel, ConfigDict, EmailStr, Field

# --- Billing -------------------------------------------------------------


class BillingAddress(BaseModel):
    street: str | None = None
    city: str | None = None
    postal_code: str | None = None
    province: str | None = None
    country: str = "ES"


# --- Patient CRUD --------------------------------------------------------


class PatientCreate(BaseModel):
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    phone: str | None = Field(default=None, max_length=20)
    email: EmailStr | None = None
    date_of_birth: date | None = None
    notes: str | None = None
    do_not_contact: bool = False
    national_id: str | None = Field(default=None, max_length=50)
    national_id_type: str | None = Field(default=None, max_length=20)
    billing_name: str | None = Field(default=None, max_length=200)
    billing_tax_id: str | None = Field(default=None, max_length=50)
    billing_address: BillingAddress | None = None
    billing_email: EmailStr | None = None


class PatientUpdate(BaseModel):
    first_name: str | None = Field(default=None, min_length=1, max_length=100)
    last_name: str | None = Field(default=None, min_length=1, max_length=100)
    phone: str | None = Field(default=None, max_length=20)
    email: EmailStr | None = None
    date_of_birth: date | None = None
    notes: str | None = None
    status: Literal["active", "archived"] | None = None
    do_not_contact: bool | None = None
    billing_name: str | None = Field(default=None, max_length=200)
    billing_tax_id: str | None = Field(default=None, max_length=50)
    billing_address: BillingAddress | None = None
    billing_email: EmailStr | None = None


class PatientResponse(BaseModel):
    id: UUID
    clinic_id: UUID
    # Immutable, backend-generated — never accepted on PatientCreate/
    # PatientUpdate. NULL only for rows that predate this column and the
    # backfill migration somehow missed (should not happen in practice).
    patient_number: str | None
    first_name: str
    last_name: str
    phone: str | None
    email: str | None
    date_of_birth: date | None
    notes: str | None
    status: str
    do_not_contact: bool
    billing_name: str | None
    billing_tax_id: str | None
    billing_address: dict | None
    billing_email: str | None
    has_complete_billing_info: bool
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class PatientBrief(BaseModel):
    """Brief patient info for lists and references across modules."""

    id: UUID
    first_name: str
    last_name: str
    phone: str | None
    email: str | None

    model_config = ConfigDict(from_attributes=True)


# --- Extended demographics ----------------------------------------------


class PatientAddress(BaseModel):
    street: str | None = None
    city: str | None = None
    postal_code: str | None = None
    province: str | None = None
    country: str = "ES"


class PatientExtendedResponse(PatientResponse):
    gender: str | None = None
    national_id: str | None = None
    national_id_type: str | None = None
    profession: str | None = None
    workplace: str | None = None
    preferred_language: str = "es"
    address: PatientAddress | None = None
    photo_url: str | None = None


class PatientExtendedUpdate(PatientUpdate):
    gender: str | None = Field(default=None, max_length=20)
    national_id: str | None = Field(default=None, max_length=50)
    national_id_type: str | None = Field(default=None, max_length=20)
    profession: str | None = Field(default=None, max_length=100)
    workplace: str | None = Field(default=None, max_length=200)
    preferred_language: str | None = Field(default=None, max_length=10)
    address: PatientAddress | None = None
    photo_url: str | None = Field(default=None, max_length=500)


class CsvRowError(BaseModel):
    row: int
    message: str


class CsvRowDuplicate(BaseModel):
    row: int
    patient_id: UUID | None
    matched_on: str


class PatientImportLogResponse(BaseModel):
    """One row of CSV/XLSX import history — see ``PatientImportLog``."""

    id: UUID
    clinic_id: UUID
    source: str
    total_rows: int
    created_count: int
    skipped_count: int
    error_count: int
    performed_by_user_id: UUID
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class PatientImportReport(BaseModel):
    """Dry-run validation or commit result for a patients CSV upload."""

    total: int
    valid: int
    created: int
    skipped: int = 0
    errors: list[CsvRowError]
    duplicates: list[CsvRowDuplicate] = []
    # Task 11: present only when the file's headers didn't already
    # satisfy the known-columns-or-full_name contract and no
    # column_mapping was supplied — optional so Task 9's pre-existing
    # report-shaped test literals keep validating untouched.
    detected_headers: list[str] | None = None
    # Task 15: populated only by the .xlsx path (CSV text cells carry no
    # such ambiguity) — never blocking, never auto-rejected, just visible.
    # Optional/empty-default for the same reason detected_headers is.
    phone_format_warnings: list[CsvRowError] = []


# --- Cross-location access (Phase 4 Batch 3) ------------------------------


class PatientLocationAccessCreate(BaseModel):
    clinic_id: UUID
    scope: Literal["treatment", "read_only"]


class PatientLocationAccessResponse(BaseModel):
    id: UUID
    patient_id: UUID
    clinic_id: UUID
    # Read off the ORM relationship (grant.clinic.name), not a second
    # query the frontend would otherwise need — the dedicated
    # /clinics/{clinic_id} lookup is deliberately 403 for any clinic but
    # the caller's own, so this is the only way the grant list can show
    # a name instead of a bare UUID. Requires the router's query to
    # eager-load `.clinic` (selectinload) or this raises on access.
    clinic_name: str = Field(validation_alias=AliasPath("clinic", "name"))
    scope: str
    granted_by_user_id: UUID
    granted_at: datetime
    revoked_by_user_id: UUID | None
    revoked_at: datetime | None

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)
