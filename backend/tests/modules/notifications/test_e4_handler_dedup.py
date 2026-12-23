"""E4 (event-handler idempotency sweep) — three handlers in
`notifications/handlers.py` enqueued a patient-facing notification with
no `dedup_key`, so a double-published event (e.g. a double-submitted
request) would double-send. Exercises the real
``NotificationGateway.enqueue`` (not mocked) — the property under test
is literally "only one row exists after publishing twice", which a
mocked enqueue can't observe.

All three handlers exercised here are transactional (declare ``db``)
as of 2026-12-23 — ``on_payment_recorded`` was the last own-session
holdout, closed by the second B34-TX fix (see its own docstring in
``handlers.py``); the module docstring line above used to say "three
own-session handlers," which was accurate when E4 landed but is no
longer true of any of them.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership
from app.modules.agenda.models import Appointment
from app.modules.notifications.handlers import NotificationHandlers
from app.modules.notifications.models import CommunicationMessage
from app.modules.patients.models import Patient


async def _patient(db: AsyncSession, clinic: Clinic) -> Patient:
    patient = Patient(
        id=uuid4(),
        clinic_id=clinic.id,
        first_name="Ana",
        last_name="Test",
        email="ana@example.com",
        status="active",
    )
    db.add(patient)
    await db.flush()
    return patient


async def _member_user_id(db: AsyncSession, clinic: Clinic) -> UUID:
    return (
        await db.execute(
            select(ClinicMembership.user_id).where(ClinicMembership.clinic_id == clinic.id)
        )
    ).scalar_one()


async def _message_count(db: AsyncSession, clinic_id: UUID, notification_type: str) -> int:
    rows = (
        await db.execute(
            select(CommunicationMessage.id).where(
                CommunicationMessage.clinic_id == clinic_id,
                CommunicationMessage.template_key == notification_type,
            )
        )
    ).all()
    return len(rows)


@pytest.mark.asyncio
async def test_payment_recorded_double_publish_enqueues_once(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    patient = await _patient(db_session, test_clinic)
    await db_session.commit()

    payload = {
        "clinic_id": str(test_clinic.id),
        "payment_id": str(uuid4()),
        "patient_id": str(patient.id),
        "amount": "50.00",
        "currency": "EUR",
        "method": "cash",
        "payment_date": datetime.now(UTC).isoformat(),
    }

    await NotificationHandlers.on_payment_recorded(payload, db=db_session)
    await NotificationHandlers.on_payment_recorded(payload, db=db_session)

    assert await _message_count(db_session, test_clinic.id, "payment_recorded") == 1


@pytest.mark.asyncio
async def test_treatment_completed_double_publish_enqueues_once(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    patient = await _patient(db_session, test_clinic)
    await db_session.commit()

    payload = {
        "clinic_id": str(test_clinic.id),
        "patient_id": str(patient.id),
        "item_id": str(uuid4()),
        "item_name": "Dental cleaning",
    }

    await NotificationHandlers.on_treatment_plan_treatment_completed(payload, db=db_session)
    await NotificationHandlers.on_treatment_plan_treatment_completed(payload, db=db_session)

    assert await _message_count(db_session, test_clinic.id, "treatment_completed") == 1


@pytest.mark.asyncio
async def test_appointment_reschedule_double_publish_enqueues_once(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    patient = await _patient(db_session, test_clinic)
    new_start = datetime.now(UTC) + timedelta(days=2)
    appointment = Appointment(
        id=uuid4(),
        clinic_id=test_clinic.id,
        patient_id=patient.id,
        professional_id=await _member_user_id(db_session, test_clinic),
        start_time=new_start,
        end_time=new_start + timedelta(hours=1),
    )
    db_session.add(appointment)
    await db_session.commit()

    payload = {
        "clinic_id": str(test_clinic.id),
        "appointment_id": str(appointment.id),
        "rescheduled": True,
        "old_start_time": (new_start - timedelta(days=1)).isoformat(),
        "new_start_time": new_start.isoformat(),
    }

    await NotificationHandlers.on_appointment_updated(payload, db=db_session)
    await NotificationHandlers.on_appointment_updated(payload, db=db_session)

    assert await _message_count(db_session, test_clinic.id, "appointment_reschedule") == 1
