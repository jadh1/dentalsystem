"""GitHub #87 (DF-86): a reschedule notification/ICS invite could show
the wrong "new" time, and a rolled-back reschedule could still leave a
queued notification behind.

Root cause: ``agenda/service.py``'s ``update_appointment`` flushes the
new ``start_time`` and publishes ``APPOINTMENT_UPDATED`` with ``db=db``
— still inside its own, uncommitted transaction. The notifications
handler used to declare no ``db`` parameter, so the event bus
(``core/events/bus.py``) dispatched it non-transactionally: it opened
its own, independent connection and re-read the Appointment fresh.
Under READ COMMITTED, that fresh read could not see the still-
uncommitted new time, so the "new" time context was built from the
stale, pre-reschedule row — and the handler's own independent commit
meant a later rollback of the actual reschedule still left that wrong
notification durably queued.

Fixed by making the handler transactional (ADR 0019, the same pattern
every sibling handler in this file already uses) — it now shares the
publisher's session, sees the flushed new value immediately, and never
commits on its own, so it only survives if the outer transaction does.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership
from app.modules.agenda.models import Appointment
from app.modules.agenda.service import AppointmentService
from app.modules.notifications.models import CommunicationMessage
from app.modules.patients.models import Patient


async def _patient(db: AsyncSession, clinic: Clinic) -> Patient:
    patient = Patient(
        id=uuid4(),
        clinic_id=clinic.id,
        first_name="Ana",
        last_name="Test",
        email="ana-reschedule@example.com",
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


async def _reschedule_message(db: AsyncSession, clinic_id: UUID) -> CommunicationMessage | None:
    return (
        await db.execute(
            select(CommunicationMessage).where(
                CommunicationMessage.clinic_id == clinic_id,
                CommunicationMessage.template_key == "appointment_reschedule",
            )
        )
    ).scalar_one_or_none()


@pytest.mark.asyncio
async def test_reschedule_notification_context_shows_the_real_new_time_not_the_stale_row(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    patient = await _patient(db_session, test_clinic)
    old_start = datetime.now(UTC) + timedelta(days=2)
    appointment = Appointment(
        id=uuid4(),
        clinic_id=test_clinic.id,
        patient_id=patient.id,
        professional_id=await _member_user_id(db_session, test_clinic),
        start_time=old_start,
        end_time=old_start + timedelta(hours=1),
    )
    db_session.add(appointment)
    await db_session.commit()

    new_start = old_start + timedelta(days=5)
    # update_appointment flushes the new start_time and publishes
    # APPOINTMENT_UPDATED with db=db_session — still uncommitted here,
    # exactly the in-flight state the old own-session handler used to
    # race against.
    await AppointmentService.update_appointment(
        db_session,
        appointment,
        {"start_time": new_start, "end_time": new_start + timedelta(hours=1)},
    )

    msg = await _reschedule_message(db_session, test_clinic.id)
    assert msg is not None, "no appointment_reschedule notification was queued"
    assert msg.context_data["appointment_time"] == new_start.isoformat()
    assert msg.context_data["old_appointment_time"] == old_start.isoformat()
    assert msg.context_data["appointment_time"] != msg.context_data["old_appointment_time"]


@pytest.mark.asyncio
async def test_rolled_back_reschedule_leaves_no_deliverable_notification(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    clinic_id = test_clinic.id  # captured before rollback — rollback expires this object
    patient = await _patient(db_session, test_clinic)
    old_start = datetime.now(UTC) + timedelta(days=3)
    appointment = Appointment(
        id=uuid4(),
        clinic_id=clinic_id,
        patient_id=patient.id,
        professional_id=await _member_user_id(db_session, test_clinic),
        start_time=old_start,
        end_time=old_start + timedelta(hours=1),
    )
    db_session.add(appointment)
    await db_session.commit()

    new_start = old_start + timedelta(days=4)
    await AppointmentService.update_appointment(
        db_session,
        appointment,
        {"start_time": new_start, "end_time": new_start + timedelta(hours=1)},
    )
    # Visible within the same, still-open transaction...
    assert await _reschedule_message(db_session, clinic_id) is not None

    # ...but the whole request is abandoned instead of committed (e.g.
    # a later step in the same request failed).
    await db_session.rollback()

    # A fresh query on the same session, after its own rollback, still
    # distinguishes the two cases: the old own-session handler committed
    # independently, on a DIFFERENT connection, so its row would remain
    # visible (committed state is committed state, regardless of which
    # connection asks) even once db_session's own transaction is gone.
    # The fix shares db_session itself, so nothing survives rollback.
    assert await _reschedule_message(db_session, clinic_id) is None
