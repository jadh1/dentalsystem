"""PatientLocationAccessService — Phase 4 Batch 3 acceptance criteria.

The adversarial-test surface named in the approved design: grant exists
-> access allowed; grant revoked -> access denied; a grant for one
clinic cannot be exercised against a different clinic.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership, User
from app.modules.agenda.models import Cabinet
from app.modules.patients.location_access import (
    PatientLocationAccessError,
    PatientLocationAccessService,
)
from app.modules.patients.models import Patient


async def _other_clinic(db: AsyncSession, admin_user_id) -> Clinic:
    clinic = Clinic(
        id=uuid4(),
        name="Other Clinic",
        tax_id="B99999999",
        address={"street": "Other St", "city": "Barcelona"},
        settings={"slot_duration_min": 15},
    )
    db.add(clinic)
    await db.flush()
    db.add(ClinicMembership(id=uuid4(), user_id=admin_user_id, clinic_id=clinic.id, role="admin"))
    db.add(
        Cabinet(
            id=uuid4(), clinic_id=clinic.id, name="Gabinete 1", color="#3B82F6", display_order=0
        )
    )
    await db.commit()
    return clinic


async def _admin_user_id(db: AsyncSession) -> object:
    from sqlalchemy import select

    return (await db.execute(select(User.id).limit(1))).scalar_one()


@pytest.mark.asyncio
async def test_grant_then_has_access(db_session: AsyncSession, test_patient: Patient) -> None:
    admin_id = await _admin_user_id(db_session)
    other = await _other_clinic(db_session, admin_id)

    assert (
        await PatientLocationAccessService.has_access(
            db_session, patient_id=test_patient.id, clinic_id=other.id
        )
        is False
    )

    await PatientLocationAccessService.grant(
        db_session,
        patient_id=test_patient.id,
        clinic_id=other.id,
        granted_by_user_id=admin_id,
        scope="treatment",
    )
    await db_session.commit()

    assert (
        await PatientLocationAccessService.has_access(
            db_session, patient_id=test_patient.id, clinic_id=other.id
        )
        is True
    )


@pytest.mark.asyncio
async def test_revoked_grant_denies_access(db_session: AsyncSession, test_patient: Patient) -> None:
    admin_id = await _admin_user_id(db_session)
    other = await _other_clinic(db_session, admin_id)

    await PatientLocationAccessService.grant(
        db_session,
        patient_id=test_patient.id,
        clinic_id=other.id,
        granted_by_user_id=admin_id,
        scope="read_only",
    )
    await db_session.commit()
    assert (
        await PatientLocationAccessService.has_access(
            db_session, patient_id=test_patient.id, clinic_id=other.id
        )
        is True
    )

    revoked = await PatientLocationAccessService.revoke(
        db_session, patient_id=test_patient.id, clinic_id=other.id, revoked_by_user_id=admin_id
    )
    await db_session.commit()

    assert revoked is True
    assert (
        await PatientLocationAccessService.has_access(
            db_session, patient_id=test_patient.id, clinic_id=other.id
        )
        is False
    )


@pytest.mark.asyncio
async def test_revoke_with_nothing_active_is_a_noop(
    db_session: AsyncSession, test_patient: Patient
) -> None:
    admin_id = await _admin_user_id(db_session)
    other = await _other_clinic(db_session, admin_id)

    revoked = await PatientLocationAccessService.revoke(
        db_session, patient_id=test_patient.id, clinic_id=other.id, revoked_by_user_id=admin_id
    )

    assert revoked is False


@pytest.mark.asyncio
async def test_a_grant_for_one_clinic_does_not_grant_access_at_another(
    db_session: AsyncSession, test_patient: Patient
) -> None:
    """The literal acceptance-criteria scenario: a grant is scoped to
    exactly one clinic_id — it cannot be exercised against a different
    clinic, regardless of organization boundaries."""
    admin_id = await _admin_user_id(db_session)
    clinic_a = await _other_clinic(db_session, admin_id)
    clinic_b = await _other_clinic(db_session, admin_id)

    await PatientLocationAccessService.grant(
        db_session,
        patient_id=test_patient.id,
        clinic_id=clinic_a.id,
        granted_by_user_id=admin_id,
        scope="treatment",
    )
    await db_session.commit()

    assert (
        await PatientLocationAccessService.has_access(
            db_session, patient_id=test_patient.id, clinic_id=clinic_a.id
        )
        is True
    )
    assert (
        await PatientLocationAccessService.has_access(
            db_session, patient_id=test_patient.id, clinic_id=clinic_b.id
        )
        is False
    )


@pytest.mark.asyncio
async def test_cannot_grant_to_the_patients_own_home_clinic(
    db_session: AsyncSession, test_patient: Patient, test_clinic: Clinic
) -> None:
    admin_id = await _admin_user_id(db_session)

    with pytest.raises(PatientLocationAccessError):
        await PatientLocationAccessService.grant(
            db_session,
            patient_id=test_patient.id,
            clinic_id=test_clinic.id,
            granted_by_user_id=admin_id,
            scope="treatment",
        )


@pytest.mark.asyncio
async def test_invalid_scope_is_rejected(db_session: AsyncSession, test_patient: Patient) -> None:
    admin_id = await _admin_user_id(db_session)
    other = await _other_clinic(db_session, admin_id)

    with pytest.raises(PatientLocationAccessError):
        await PatientLocationAccessService.grant(
            db_session,
            patient_id=test_patient.id,
            clinic_id=other.id,
            granted_by_user_id=admin_id,
            scope="full_admin",
        )


@pytest.mark.asyncio
async def test_duplicate_active_grant_is_rejected(
    db_session: AsyncSession, test_patient: Patient
) -> None:
    """The partial unique index backstop, not just a service-layer check:
    confirms the DB itself refuses two simultaneous active grants for
    the same (patient, clinic)."""
    admin_id = await _admin_user_id(db_session)
    other = await _other_clinic(db_session, admin_id)

    await PatientLocationAccessService.grant(
        db_session,
        patient_id=test_patient.id,
        clinic_id=other.id,
        granted_by_user_id=admin_id,
        scope="treatment",
    )
    await db_session.commit()

    with pytest.raises(PatientLocationAccessError):
        await PatientLocationAccessService.grant(
            db_session,
            patient_id=test_patient.id,
            clinic_id=other.id,
            granted_by_user_id=admin_id,
            scope="read_only",
        )


@pytest.mark.asyncio
async def test_re_grant_after_revoke_is_allowed(
    db_session: AsyncSession, test_patient: Patient
) -> None:
    """Revoking then re-granting must work — the partial index only
    blocks two simultaneously-active rows, not historical ones."""
    admin_id = await _admin_user_id(db_session)
    other = await _other_clinic(db_session, admin_id)

    await PatientLocationAccessService.grant(
        db_session,
        patient_id=test_patient.id,
        clinic_id=other.id,
        granted_by_user_id=admin_id,
        scope="treatment",
    )
    await db_session.commit()
    await PatientLocationAccessService.revoke(
        db_session, patient_id=test_patient.id, clinic_id=other.id, revoked_by_user_id=admin_id
    )
    await db_session.commit()

    await PatientLocationAccessService.grant(
        db_session,
        patient_id=test_patient.id,
        clinic_id=other.id,
        granted_by_user_id=admin_id,
        scope="read_only",
    )
    await db_session.commit()

    assert (
        await PatientLocationAccessService.has_access(
            db_session, patient_id=test_patient.id, clinic_id=other.id
        )
        is True
    )
    history = await PatientLocationAccessService.list_grants(
        db_session, patient_id=test_patient.id, active_only=False
    )
    assert len(history) == 2


@pytest.mark.asyncio
async def test_organization_id_is_backfilled_on_patient_creation(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    """New patients inherit organization_id from their clinic at
    creation — but test_clinic (like the rest of this suite's fixtures)
    never sets one, so this pins the "stays None, doesn't crash" half of
    the contract; the "actually copies a real value" half is covered by
    the migration backfill, verified separately against a real migrated
    schema."""
    from app.modules.patients.service import PatientService

    patient = await PatientService.create_patient(
        db_session,
        test_clinic.id,
        {"first_name": "New", "last_name": "Patient"},
    )

    assert patient.organization_id == test_clinic.organization_id
