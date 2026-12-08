"""Patient entity.

Fase B.4 dropped the JSONB medical blobs (``medical_history``,
``emergency_contact``, ``legal_guardian``) that used to live here;
those fields normalize into the ``patients_clinical`` module's
per-row tables. Alerts moved with them to
``PatientsClinicalService.compute_alerts``.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base, TimestampMixin

if TYPE_CHECKING:
    from app.core.auth.models import Clinic


class Patient(Base, TimestampMixin):
    """Patient entity."""

    __tablename__ = "patients"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)
    # Immutable, backend-generated, human-facing identifier — independent
    # of name/phone/national ID, which can all change or be absent.
    # Allocated once by PatientService.allocate_patient_number (row-locked
    # counter, same concurrency-safe pattern as
    # billing.InvoiceSeriesService.generate_number) and never edited
    # afterward. Nullable only because pre-existing rows are backfilled by
    # the migration that introduces this column, not because a patient can
    # legitimately lack one going forward.
    patient_number: Mapped[str | None] = mapped_column(String(20), default=None)
    # Denormalized from clinic.organization_id at write time, never
    # recomputed (Phase 4 Batch 3, BASE_SYSTEM_PHASE2_FOUNDATION.md) — an
    # indexed, efficient "all patients in this organization" query without
    # a join through clinics. Backfilled for existing rows by pat_0004;
    # new rows are stamped by PatientService.create from ctx.clinic's own
    # organization_id.
    organization_id: Mapped[UUID | None] = mapped_column(ForeignKey("organizations.id"), index=True)
    first_name: Mapped[str] = mapped_column(String(100))
    last_name: Mapped[str] = mapped_column(String(100))
    phone: Mapped[str | None] = mapped_column(String(20))
    email: Mapped[str | None] = mapped_column(String(255))
    date_of_birth: Mapped[date | None] = mapped_column(Date)
    notes: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="active")  # active, archived
    # Operational opt-out: when true, recalls / outreach modules must
    # exclude the patient from active call lists and surface them in a
    # ``needs_review`` bucket instead.
    do_not_contact: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # Extended demographics
    gender: Mapped[str | None] = mapped_column(String(20))  # male, female, other, prefer_not_say
    national_id: Mapped[str | None] = mapped_column(String(50))  # DNI/NIE/Passport
    national_id_type: Mapped[str | None] = mapped_column(String(20))  # dni, nie, passport
    profession: Mapped[str | None] = mapped_column(String(100))
    workplace: Mapped[str | None] = mapped_column(String(200))
    preferred_language: Mapped[str] = mapped_column(String(10), default="es")
    address: Mapped[dict | None] = mapped_column(JSONB)
    photo_url: Mapped[str | None] = mapped_column(String(500))

    # Billing
    billing_name: Mapped[str | None] = mapped_column(String(200), default=None)
    billing_tax_id: Mapped[str | None] = mapped_column(String(50), default=None)
    billing_address: Mapped[dict | None] = mapped_column(JSONB, default=None)
    billing_email: Mapped[str | None] = mapped_column(String(255), default=None)

    __table_args__ = (
        # Partial, not a plain UniqueConstraint: NULL stays legal forever
        # at the schema level (defense in depth only — the application
        # path always allocates one), so two NULLs must not collide.
        Index(
            "ix_patients_clinic_patient_number",
            "clinic_id",
            "patient_number",
            unique=True,
            postgresql_where=text("patient_number IS NOT NULL"),
        ),
    )

    # Relationships
    #
    # ``patients`` is foundational (``manifest.depends = []``) so it
    # cannot point at consumer modules (``agenda``,
    # ``patient_timeline``, etc.) without inverting the DAG. Sibling
    # modules declare their own ``patient`` relationship without
    # ``back_populates`` — callers that need ``patient.appointments``
    # must query agenda explicitly.
    clinic: Mapped[Clinic] = relationship(back_populates="patients")

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"

    @property
    def effective_billing_name(self) -> str:
        """Name printed on invoices: explicit billing name or the patient's own."""
        return self.billing_name or self.full_name

    @property
    def effective_billing_tax_id(self) -> str | None:
        """Tax id printed on invoices: explicit billing tax id, else DNI/NIE.

        A passport is an identity document but not a tax id, so it never
        doubles as NIF.
        """
        if self.billing_tax_id:
            return self.billing_tax_id
        if self.national_id and self.national_id_type != "passport":
            return self.national_id
        return None

    @property
    def has_complete_billing_info(self) -> bool:
        """Check if patient has minimum billing info for invoicing."""
        return bool(self.effective_billing_tax_id)


class PatientLocationAccess(Base, TimestampMixin):
    """Controlled cross-location access grant (Phase 4 Batch 3).

    The *only* new authorization primitive for patient cross-location
    sharing (``BASE_SYSTEM_PHASE2_FOUNDATION.md``'s approved design): a
    clinic other than the patient's own ``clinic_id`` sees the patient
    only if an explicit, revocable, audited row exists here. Every other
    ``clinic_id``-scoped table (appointments, invoices, payments,
    treatment plans — 57 of them) keeps filtering on its own ``clinic_id``
    exactly as before this table existed; this is additive, not a
    retrofit. No automatic unrestricted access, and never inferred from
    matching name/phone/email — a grant is always an explicit staff
    action naming a ``granted_by_user_id``.

    A row is never deleted, only revoked (``revoked_at`` stamped) — the
    row itself is the audit trail of who granted/revoked cross-location
    access and when. ``ix_patient_location_access_active`` (partial
    unique index, ``revoked_at IS NULL``) allows unlimited historical
    rows per ``(patient_id, clinic_id)`` but at most one *active* grant
    at a time, mirroring this codebase's established pattern for exactly
    this shape (``gdpr``'s ``retention_policies`` active-row backstop).
    """

    __tablename__ = "patient_location_access"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    patient_id: Mapped[UUID] = mapped_column(
        ForeignKey("patients.id", ondelete="CASCADE"), index=True
    )
    # The location being granted access — never the patient's own home
    # clinic_id (that access is implicit and unconditional; granting it
    # explicitly would be meaningless and is rejected at the service
    # layer, not here).
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)
    # One-directional (no back_populates) — Clinic has no need for a
    # collection of every grant naming it, only the UI resolving a
    # grant's clinic name needs this direction.
    clinic: Mapped[Clinic] = relationship()
    granted_by_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # "treatment" (full clinical read/write at the granted location) or
    # "read_only" (chart visibility without write access) — the only two
    # values the approved design names; enforced at the Pydantic/service
    # layer (an additive column, no DB CHECK, so a future third scope
    # value never needs a migration).
    scope: Mapped[str] = mapped_column(String(20))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    revoked_by_user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"), default=None)

    __table_args__ = (
        # Partial unique index, not a plain UniqueConstraint: Postgres
        # never treats two NULLs as equal, so a regular unique constraint
        # on (patient_id, clinic_id, revoked_at) would let two active
        # (revoked_at IS NULL) rows coexist — exactly the bug the
        # retention_policies backstop this mirrors exists to prevent.
        Index(
            "ix_patient_location_access_active",
            "patient_id",
            "clinic_id",
            unique=True,
            postgresql_where=text("revoked_at IS NULL"),
        ),
    )


class PatientSequence(Base, TimestampMixin):
    """One row per clinic: the row-locked counter behind
    ``patient_number``. Same concurrency-safe shape as
    ``billing.InvoiceSeries`` (``.with_for_update()`` in
    ``PatientService.allocate_patient_number``), simplified — patients
    have no series concept (no prefix choice, no yearly reset), just one
    counter per clinic.
    """

    __tablename__ = "patient_sequences"

    clinic_id: Mapped[UUID] = mapped_column(
        ForeignKey("clinics.id"), primary_key=True
    )
    current_number: Mapped[int] = mapped_column(default=0)


class PatientImportLog(Base, TimestampMixin):
    """Append-only audit row for one CSV/XLSX patient-import commit.

    Written in the same database transaction as the created ``Patient``
    rows (``import_patients_csv`` in ``router.py``) so a partial-batch
    failure can never leave a log claiming N created while fewer than N
    (or a different N) are actually visible in ``Patient`` — see
    ``test_a_mid_batch_failure_rolls_back_both_patients_and_the_log_row``
    in ``test_patient_csv_import.py``. Never written on a dry run
    (``dry_run=true``, the default) — only a real commit writes one.
    """

    __tablename__ = "patient_import_logs"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)
    source: Mapped[str] = mapped_column(String(10))  # "csv" | "xlsx"
    total_rows: Mapped[int] = mapped_column(Integer)
    created_count: Mapped[int] = mapped_column(Integer)
    skipped_count: Mapped[int] = mapped_column(Integer)
    error_count: Mapped[int] = mapped_column(Integer)
    performed_by_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
