"""Appointment reminders must track the slot they're for, and a queued
reminder must not survive a reschedule or cancellation it was never meant
to apply to.

Three defects pinned here:

1. The reminder sweep's ``dedup_key`` (``tasks.py``) was keyed only on
   ``appointment.id``. Once one reminder had been sent for an appointment,
   that key permanently blocked any future reminder for the same
   appointment id — even after a reschedule to a materially different
   time. Fix: the key now incorporates ``start_time``, so a new slot gets
   a fresh key.
2. ``notifications`` never subscribed to ``EventType.APPOINTMENT_UPDATED``
   — a pure time-only reschedule triggered zero handler calls. Fix: wire
   it to a new ``on_appointment_updated`` handler that retracts the stale
   queued reminder for the old slot (the normal 5-minute sweep then picks
   up the new slot on its own, now unblocked by the slot-aware key).
3. ``on_appointment_cancelled`` enqueued the cancellation notice but never
   retracted an already-queued reminder for the cancelled appointment —
   ``dispatch_outbox`` would still send it on its next 45s tick. Fix: both
   handlers call a shared retraction helper that marks not-yet-dispatched
   reminder rows ``skipped``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership
from app.core.events.types import EventType
from app.modules.agenda.models import Appointment
from app.modules.notifications import NotificationsModule
from app.modules.notifications.gateway import NotificationGateway
from app.modules.notifications.handlers import NotificationHandlers
from app.modules.notifications.models import ClinicNotificationSettings, CommunicationMessage
from app.modules.notifications.tasks import process_appointment_reminders
from app.modules.patients.models import Patient


async def _member_user_id(db: AsyncSession, clinic: Clinic) -> UUID:
    return (
        await db.execute(
            select(ClinicMembership.user_id).where(ClinicMembership.clinic_id == clinic.id)
        )
    ).scalar_one()


async def _patient(db: AsyncSession, clinic: Clinic) -> Patient:
    patient = Patient(
        id=uuid4(),
        clinic_id=clinic.id,
        first_name="Ana",
        last_name="Test",
        email="ana@example.com",
        phone="+34600111222",
        status="active",
    )
    db.add(patient)
    await db.flush()
    return patient


async def _appointment(db: AsyncSession, clinic: Clinic, patient: Patient, start) -> Appointment:
    appointment = Appointment(
        id=uuid4(),
        clinic_id=clinic.id,
        patient_id=patient.id,
        professional_id=await _member_user_id(db, clinic),
        start_time=start,
        end_time=start + timedelta(hours=1),
    )
    db.add(appointment)
    await db.commit()
    return appointment


async def _clinic_settings(db: AsyncSession, clinic: Clinic) -> None:
    db.add(ClinicNotificationSettings(clinic_id=clinic.id))
    await db.commit()


async def _reminder_rows(db: AsyncSession, clinic_id: UUID) -> list[CommunicationMessage]:
    return list(
        (
            await db.execute(
                select(CommunicationMessage).where(
                    CommunicationMessage.clinic_id == clinic_id,
                    CommunicationMessage.template_key == "appointment_reminder",
                )
            )
        )
        .scalars()
        .all()
    )


@pytest.mark.asyncio
async def test_appointment_updated_is_wired_in_event_handlers() -> None:
    """notifications must subscribe to appointment.updated (defect #1)."""
    handlers = NotificationsModule().get_event_handlers()
    assert EventType.APPOINTMENT_UPDATED in handlers
    assert handlers[EventType.APPOINTMENT_UPDATED] is NotificationHandlers.on_appointment_updated


@pytest.mark.asyncio
async def test_reschedule_into_window_gets_a_fresh_reminder(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    """A reminder already sent for the OLD slot must not block a new one
    for a rescheduled slot (defect #2 — dedup keyed on appointment id only).
    """
    await _clinic_settings(db_session, test_clinic)
    patient = await _patient(db_session, test_clinic)

    # Appointment originally far outside the reminder window; a reminder
    # was already sent for that original slot (simulates history before
    # the reschedule — this is exactly what the old id-only dedup_key
    # would have recorded).
    old_start = datetime.now(UTC) + timedelta(days=10)
    appointment = await _appointment(db_session, test_clinic, patient, old_start)
    db_session.add(
        CommunicationMessage(
            clinic_id=test_clinic.id,
            channel="email",
            to_address=patient.email,
            patient_id=patient.id,
            template_key="appointment_reminder",
            status="sent",
            dedup_key=f"appointment_reminder:{appointment.id}:{old_start.isoformat()}",
        )
    )
    await db_session.commit()

    # Reschedule into the reminder window (new slot, new start_time).
    new_start = datetime.now(UTC) + timedelta(hours=12)
    appointment.start_time = new_start
    appointment.end_time = new_start + timedelta(hours=1)
    await db_session.commit()

    await process_appointment_reminders()

    rows = await _reminder_rows(db_session, test_clinic.id)
    # The historical "sent" row for the old slot, plus a fresh row for the
    # new slot — never blocked by the old appointment-id-only key.
    assert len(rows) == 2
    new_rows = [
        r
        for r in rows
        if r.dedup_key != f"appointment_reminder:{appointment.id}:{old_start.isoformat()}"
    ]
    assert len(new_rows) == 1
    assert new_rows[0].status in ("queued", "skipped")
    assert new_start.isoformat() in (new_rows[0].dedup_key or "")


@pytest.mark.asyncio
async def test_appointment_cancelled_retracts_a_queued_reminder(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    """Cancelling an appointment must retract any reminder already queued
    for it — dispatch_outbox must not send it on its next tick (defect #3).
    """
    patient = await _patient(db_session, test_clinic)
    start = datetime.now(UTC) + timedelta(hours=5)
    appointment = await _appointment(db_session, test_clinic, patient, start)

    queued = CommunicationMessage(
        clinic_id=test_clinic.id,
        channel="email",
        to_address=patient.email,
        patient_id=patient.id,
        template_key="appointment_reminder",
        status="queued",
        dedup_key=f"appointment_reminder:{appointment.id}:{start.isoformat()}",
    )
    db_session.add(queued)
    await db_session.commit()

    await NotificationHandlers.on_appointment_cancelled(
        {
            "clinic_id": str(test_clinic.id),
            "appointment_id": str(appointment.id),
            "reason": "patient request",
        },
        db=db_session,
    )
    await db_session.commit()

    await db_session.refresh(queued)
    assert queued.status == "skipped"


@pytest.mark.asyncio
async def test_appointment_updated_retracts_stale_reminder_for_old_slot(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    """on_appointment_updated must retract the reminder queued for the slot
    the appointment no longer occupies (defect #1 + #2 combined)."""
    patient = await _patient(db_session, test_clinic)
    old_start = datetime.now(UTC) + timedelta(hours=5)
    appointment = await _appointment(db_session, test_clinic, patient, old_start)

    stale = CommunicationMessage(
        clinic_id=test_clinic.id,
        channel="email",
        to_address=patient.email,
        patient_id=patient.id,
        template_key="appointment_reminder",
        status="queued",
        dedup_key=f"appointment_reminder:{appointment.id}:{old_start.isoformat()}",
    )
    db_session.add(stale)
    await db_session.commit()

    # Reschedule the row itself (agenda already applied this before
    # publishing — the event payload carries no start_time).
    new_start = datetime.now(UTC) + timedelta(hours=20)
    appointment.start_time = new_start
    appointment.end_time = new_start + timedelta(hours=1)
    await db_session.commit()

    await NotificationHandlers.on_appointment_updated(
        {
            "clinic_id": str(test_clinic.id),
            "appointment_id": str(appointment.id),
            "patient_id": str(patient.id),
        }
    )

    await db_session.refresh(stale)
    assert stale.status == "skipped"


@pytest.mark.asyncio
async def test_retract_leaves_already_sent_reminder_untouched(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    """Retraction must only touch not-yet-dispatched rows (queued/failed) —
    a reminder that already went out stays as the send audit."""
    patient = await _patient(db_session, test_clinic)
    start = datetime.now(UTC) + timedelta(hours=5)
    appointment = await _appointment(db_session, test_clinic, patient, start)

    sent = CommunicationMessage(
        clinic_id=test_clinic.id,
        channel="email",
        to_address=patient.email,
        patient_id=patient.id,
        template_key="appointment_reminder",
        status="sent",
        dedup_key=f"appointment_reminder:{appointment.id}:{start.isoformat()}",
    )
    db_session.add(sent)
    await db_session.commit()

    count = await NotificationGateway.retract_appointment_reminders(
        db_session, test_clinic.id, appointment.id, reason="appointment_cancelled"
    )
    await db_session.commit()

    assert count == 0
    await db_session.refresh(sent)
    assert sent.status == "sent"
