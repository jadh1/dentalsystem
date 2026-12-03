"""PatientLocationAccessService — grant/revoke/check cross-location access.

Phase 4 Batch 3 (``BASE_SYSTEM_PHASE2_FOUNDATION.md``). The only new
authorization primitive for controlled cross-location patient sharing —
see ``PatientLocationAccess``'s own docstring in ``models.py`` for the
full design rationale. No HTTP endpoint or frontend UI exists yet
(explicitly deferred per the approved batch scope: "a UI for staff to
grant/revoke cross-location access is a separate, later frontend task")
— this is the data-model + service layer the later UI and the Phase 7
tenant-isolation audit both build on.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from .models import Patient, PatientLocationAccess

VALID_SCOPES = ("treatment", "read_only")


class PatientLocationAccessError(ValueError):
    """A grant/revoke request violates the access-control invariants."""


class PatientLocationAccessService:
    @staticmethod
    async def grant(
        db: AsyncSession,
        *,
        patient_id: UUID,
        clinic_id: UUID,
        granted_by_user_id: UUID,
        scope: str,
    ) -> PatientLocationAccess:
        """Grant ``clinic_id`` explicit cross-location access to ``patient_id``.

        Raises ``PatientLocationAccessError`` for a scope outside
        ``VALID_SCOPES``, for the patient's own home clinic (that access
        is implicit and unconditional — granting it explicitly would be
        meaningless and would also collide with no real "other location"
        semantics), or for a patient not found at all. An already-active
        grant for the same ``(patient_id, clinic_id)`` raises via the
        partial unique index (``ix_patient_location_access_active``) —
        caught here and re-raised as the same typed error so callers
        don't need to know the underlying DB constraint name.
        """
        if scope not in VALID_SCOPES:
            raise PatientLocationAccessError(f"scope must be one of {VALID_SCOPES}, got {scope!r}")

        patient = await db.get(Patient, patient_id)
        if patient is None:
            raise PatientLocationAccessError(f"no such patient: {patient_id}")
        if patient.clinic_id == clinic_id:
            raise PatientLocationAccessError(
                "cannot grant cross-location access to the patient's own home clinic"
            )

        grant = PatientLocationAccess(
            patient_id=patient_id,
            clinic_id=clinic_id,
            granted_by_user_id=granted_by_user_id,
            scope=scope,
        )
        db.add(grant)
        try:
            await db.flush()
        except IntegrityError as exc:
            raise PatientLocationAccessError(
                f"an active grant already exists for patient {patient_id} at clinic {clinic_id}"
            ) from exc
        return grant

    @staticmethod
    async def revoke(
        db: AsyncSession,
        *,
        patient_id: UUID,
        clinic_id: UUID,
        revoked_by_user_id: UUID,
    ) -> bool:
        """Revoke the active grant, if one exists. Returns ``False`` (a
        no-op, not an error) when there is nothing active to revoke —
        callers already hold the result of ``has_access`` or a grant
        list when they decide to revoke, so a missing grant here is
        either a race or a repeat click, not a caller bug."""
        result = await db.execute(
            select(PatientLocationAccess).where(
                PatientLocationAccess.patient_id == patient_id,
                PatientLocationAccess.clinic_id == clinic_id,
                PatientLocationAccess.revoked_at.is_(None),
            )
        )
        grant = result.scalar_one_or_none()
        if grant is None:
            return False
        grant.revoked_at = datetime.now(UTC)
        grant.revoked_by_user_id = revoked_by_user_id
        await db.flush()
        return True

    @staticmethod
    async def has_access(db: AsyncSession, *, patient_id: UUID, clinic_id: UUID) -> bool:
        """Whether ``clinic_id`` currently has an active grant for
        ``patient_id``. The patient's own home ``clinic_id`` is NOT
        checked here — callers must check that separately (it is
        implicit, unconditional access, not a grant row) — this answers
        only "is there an explicit cross-location grant," matching the
        model's own scope."""
        return (
            await db.scalar(
                select(PatientLocationAccess.id).where(
                    PatientLocationAccess.patient_id == patient_id,
                    PatientLocationAccess.clinic_id == clinic_id,
                    PatientLocationAccess.revoked_at.is_(None),
                )
            )
        ) is not None

    @staticmethod
    async def list_grants(
        db: AsyncSession, *, patient_id: UUID, active_only: bool = True
    ) -> list[PatientLocationAccess]:
        """Every grant (active, or including revoked history) for one patient.

        Eager-loads ``.clinic`` — the UI needs the target clinic's name,
        not just its id, and there is no other endpoint that would let it
        resolve a clinic it doesn't belong to (``/clinics/{id}`` 403s for
        any clinic but the caller's own).
        """
        stmt = (
            select(PatientLocationAccess)
            .where(PatientLocationAccess.patient_id == patient_id)
            .options(selectinload(PatientLocationAccess.clinic))
        )
        if active_only:
            stmt = stmt.where(PatientLocationAccess.revoked_at.is_(None))
        result = await db.execute(stmt.order_by(PatientLocationAccess.granted_at.desc()))
        return list(result.scalars().all())
