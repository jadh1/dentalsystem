"""patient_number: immutable, backend-generated, concurrency-safe.

System-wide UI/UX repair program finding: the New Patient form's "ID
document" field was national_id (a real but optional legal field),
never an actual internal reference — no backend-generated identifier
existed before this. PatientService.allocate_patient_number is the
patients-module equivalent of
billing.InvoiceSeriesService.generate_number (row-locked per-clinic
counter), not a copy-paste of it — patients have no series/prefix
concept, just one counter per clinic.
"""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.auth.models import Clinic
from app.modules.patients.models import Patient, PatientSequence
from app.modules.patients.service import PatientService
from tests.conftest import TEST_DATABASE_URL


@pytest.mark.asyncio
async def test_create_patient_allocates_a_sequential_number(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    first = await PatientService.create_patient(
        db_session, test_clinic.id, {"first_name": "A", "last_name": "One"}
    )
    second = await PatientService.create_patient(
        db_session, test_clinic.id, {"first_name": "B", "last_name": "Two"}
    )
    assert first.patient_number is not None
    assert second.patient_number is not None
    assert first.patient_number != second.patient_number
    # Strictly increasing — not just "different".
    first_n = int(first.patient_number.split("-")[1])
    second_n = int(second.patient_number.split("-")[1])
    assert second_n == first_n + 1


@pytest.mark.asyncio
async def test_patient_number_is_scoped_per_clinic(db_session: AsyncSession) -> None:
    clinic_a = Clinic(name="Clinic A", tax_id="B00000A01", timezone="UTC", settings={})
    clinic_b = Clinic(name="Clinic B", tax_id="B00000B01", timezone="UTC", settings={})
    db_session.add_all([clinic_a, clinic_b])
    await db_session.flush()

    patient_a = await PatientService.create_patient(
        db_session, clinic_a.id, {"first_name": "A", "last_name": "Clinic"}
    )
    patient_b = await PatientService.create_patient(
        db_session, clinic_b.id, {"first_name": "B", "last_name": "Clinic"}
    )
    # Both clinics' first patient is P-000001 — the uniqueness scope is
    # per-clinic, not global (matches the partial unique index's columns).
    assert patient_a.patient_number == "P-000001"
    assert patient_b.patient_number == "P-000001"


@pytest.mark.asyncio
async def test_update_patient_never_changes_the_number(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    patient = await PatientService.create_patient(
        db_session, test_clinic.id, {"first_name": "Immutable", "last_name": "Patient"}
    )
    original = patient.patient_number
    await PatientService.update_patient(db_session, patient, {"first_name": "Renamed"})
    assert patient.patient_number == original


@pytest.mark.asyncio
async def test_concurrent_patient_creation_never_collides(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    """Two genuinely separate connections creating a patient for the same
    clinic at the same time must never allocate the same patient_number —
    the row lock in allocate_patient_number() is what prevents it."""
    await db_session.commit()  # test_clinic visible to the other connections below

    engine_a = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
    engine_b = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)

    async def _create(engine, suffix: str):
        sessionmaker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        async with sessionmaker() as db:
            patient = await PatientService.create_patient(
                db, test_clinic.id, {"first_name": "Concurrent", "last_name": suffix}
            )
            await db.commit()
            return patient

    try:
        patient_a, patient_b = await asyncio.gather(
            _create(engine_a, "A"),
            _create(engine_b, "B"),
        )
    finally:
        await engine_a.dispose()
        await engine_b.dispose()

    assert patient_a.patient_number != patient_b.patient_number

    # And the sequence row itself reflects exactly 2 allocations, not 1
    # (which a lost-update race would have produced) or a crash.
    other_engine = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
    try:
        sessionmaker = async_sessionmaker(other_engine, class_=AsyncSession)
        async with sessionmaker() as check_db:
            sequence = (
                await check_db.execute(
                    select(PatientSequence).where(PatientSequence.clinic_id == test_clinic.id)
                )
            ).scalar_one()
            assert sequence.current_number == 2
    finally:
        await other_engine.dispose()
