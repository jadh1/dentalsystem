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
            dedup_key=f"appointment_reminder:{appointment.id}:{appointment.revision}",
        )
    )
    await db_session.commit()

    # Reschedule into the reminder window via the real service path, so
    # ``revision`` increments exactly like a genuine reschedule would
    # (GitHub #88, DF-87 — a raw column mutation wouldn't advance it).
    from app.modules.agenda.service import AppointmentService

    new_start = datetime.now(UTC) + timedelta(hours=12)
    await AppointmentService.update_appointment(
        db_session,
        appointment,
        {"start_time": new_start, "end_time": new_start + timedelta(hours=1)},
        changed_by=None,
    )
    await db_session.commit()
    assert appointment.revision == 1

    await process_appointment_reminders()

    rows = await _reminder_rows(db_session, test_clinic.id)
    # The historical "sent" row for the old revision, plus a fresh row
    # for the new one — never blocked by the old appointment-id-only key.
    assert len(rows) == 2
    new_rows = [r for r in rows if r.dedup_key != f"appointment_reminder:{appointment.id}:0"]
    assert len(new_rows) == 1
    assert new_rows[0].status in ("queued", "skipped")
    assert new_rows[0].dedup_key == f"appointment_reminder:{appointment.id}:1"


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
            "rescheduled": True,
        },
        db=db_session,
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


@pytest.mark.asyncio
async def test_a_field_only_edit_never_retracts_the_queued_reminder(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    """GitHub #88 (DF-87): a field-only edit (no start_time change) must
    leave an already-queued reminder for the still-current slot alone.
    Retracting it unconditionally used to mark the row "skipped," and
    since ``enqueue``'s dedup check is status-agnostic, that permanently
    blocked any future reminder for the appointment's current revision."""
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
        dedup_key=f"appointment_reminder:{appointment.id}:{appointment.revision}",
    )
    db_session.add(queued)
    await db_session.commit()

    # A plain field edit -- no "rescheduled" key, matching the real
    # payload agenda/service.py publishes when start_time is unchanged.
    await NotificationHandlers.on_appointment_updated(
        {
            "clinic_id": str(test_clinic.id),
            "appointment_id": str(appointment.id),
            "patient_id": str(patient.id),
        },
        db=db_session,
    )

    await db_session.refresh(queued)
    assert queued.status == "queued", "an ordinary field edit must preserve the queued reminder"


@pytest.mark.asyncio
async def test_rescheduling_back_to_a_previous_slot_does_not_collide_on_dedup_key(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    """GitHub #88 (DF-87): A -> B -> A must not reuse slot A's old
    dedup_key -- the revision-aware key gives each distinct scheduling
    decision its own identity even when the destination slot repeats."""
    from app.modules.agenda.service import AppointmentService

    patient = await _patient(db_session, test_clinic)
    slot_a = datetime.now(UTC) + timedelta(days=5)
    slot_b = datetime.now(UTC) + timedelta(days=6)
    appointment = await _appointment(db_session, test_clinic, patient, slot_a)
    assert appointment.revision == 0

    await AppointmentService.update_appointment(
        db_session,
        appointment,
        {"start_time": slot_b, "end_time": slot_b + timedelta(hours=1)},
        changed_by=None,
    )
    await db_session.commit()
    assert appointment.revision == 1
    key_b = f"appointment_reminder:{appointment.id}:{appointment.revision}"

    await AppointmentService.update_appointment(
        db_session,
        appointment,
        {"start_time": slot_a, "end_time": slot_a + timedelta(hours=1)},
        changed_by=None,
    )
    await db_session.commit()
    assert appointment.revision == 2
    key_a_again = f"appointment_reminder:{appointment.id}:{appointment.revision}"

    assert key_a_again != key_b
    assert key_a_again != f"appointment_reminder:{appointment.id}:0"


@pytest.mark.asyncio
async def test_ics_sequence_strictly_increases_across_successive_reschedules(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    """GitHub #89 (DF-88): the reschedule-notification's calendar
    invite must carry a strictly increasing SEQUENCE -- a hardcoded
    ``1`` repeats itself on a second reschedule, letting a calendar
    client ignore the later update per RFC 5545 §3.8.7.4."""
    import base64

    patient = await _patient(db_session, test_clinic)
    start = datetime.now(UTC) + timedelta(days=3)
    appointment = await _appointment(db_session, test_clinic, patient, start)

    async def _reschedule_to(new_start) -> int:
        appointment.revision += 1
        appointment.start_time = new_start
        appointment.end_time = new_start + timedelta(hours=1)
        await db_session.commit()
        await NotificationHandlers.on_appointment_updated(
            {
                "clinic_id": str(test_clinic.id),
                "appointment_id": str(appointment.id),
                "patient_id": str(patient.id),
                "rescheduled": True,
                "old_start_time": start.isoformat(),
                "new_start_time": new_start.isoformat(),
            },
            db=db_session,
        )
        row = (
            (
                await db_session.execute(
                    select(CommunicationMessage)
                    .where(
                        CommunicationMessage.clinic_id == test_clinic.id,
                        CommunicationMessage.template_key == "appointment_reschedule",
                        CommunicationMessage.dedup_key
                        == f"appointment_reschedule:{appointment.id}:{new_start.isoformat()}",
                    )
                    .order_by(CommunicationMessage.created_at.desc())
                )
            )
            .scalars()
            .first()
        )
        assert row is not None, "the reschedule notification must have been enqueued"
        ics_b64 = row.context_data["_ics_attachment"]["content"]
        ics_text = base64.b64decode(ics_b64).decode("utf-8")
        import re

        match = re.search(r"SEQUENCE:(\d+)", ics_text)
        assert match is not None
        return int(match.group(1))

    first_sequence = await _reschedule_to(start + timedelta(days=1))
    second_sequence = await _reschedule_to(start + timedelta(days=2))

    assert first_sequence == 1
    assert second_sequence == 2
    assert second_sequence > first_sequence


@pytest.mark.asyncio
async def test_queueing_a_reminder_never_logs_the_raw_recipient_address(
    db_session: AsyncSession, test_clinic: Clinic, caplog
) -> None:
    """GitHub #129 (DF-125): the reminder sweep used to log
    ``f"... to {msg.to_address}"`` at info level — the patient's raw
    email or phone, in plain operational logs. It must log only an
    opaque message id + channel, same convention as
    core/email/providers/smtp.py's own ``extra={"message_id": ...}``.
    """
    await _clinic_settings(db_session, test_clinic)
    patient = await _patient(db_session, test_clinic)
    start = datetime.now(UTC) + timedelta(hours=12)
    await _appointment(db_session, test_clinic, patient, start)

    with caplog.at_level("INFO", logger="app.modules.notifications.tasks"):
        await process_appointment_reminders()

    # Scoped to this module's own logger — SQLAlchemy's query-echo logging
    # is a different, pre-existing concern (it legitimately logs bound
    # parameters, including the email, as part of the INSERT statement
    # itself) and isn't what #129 is about.
    task_records = [r for r in caplog.records if r.name == "app.modules.notifications.tasks"]
    assert task_records, "expected at least one log record from the sweep"
    for record in task_records:
        rendered = record.getMessage()
        assert patient.email not in rendered
        assert patient.phone not in rendered

    queued_record = next(r for r in task_records if r.getMessage() == "Queued appointment reminder")
    assert hasattr(queued_record, "message_id")
    assert hasattr(queued_record, "channel")


@pytest.mark.asyncio
async def test_reminder_job_summary_calls_it_queued_not_sent(
    db_session: AsyncSession, test_clinic: Clinic, caplog
) -> None:
    """GitHub #129: the sweep only enqueues — dispatch happens later, in
    a separate pass — so the summary line must say "queued", never
    "sent" (which implies the provider already accepted it)."""
    await _clinic_settings(db_session, test_clinic)
    patient = await _patient(db_session, test_clinic)
    start = datetime.now(UTC) + timedelta(hours=12)
    await _appointment(db_session, test_clinic, patient, start)

    with caplog.at_level("INFO", logger="app.modules.notifications.tasks"):
        await process_appointment_reminders()

    summary = next(r for r in caplog.records if "Reminder job complete" in r.getMessage())
    assert "queued" in summary.getMessage()
    assert "sent" not in summary.getMessage()


@pytest.mark.asyncio
async def test_cancellation_mid_sweep_prevents_a_reminder_for_a_cancelled_appointment(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    """GitHub #122 (DF-119): simulates the real race — the sweep's
    candidate query sees the appointment as "scheduled", then a genuine
    *concurrent* cancellation (a separate session, its own commit) lands
    before the sweep reaches the provider-facing enqueue call. The old
    code had nothing re-checking eligibility between candidate selection
    and enqueue; the fix's pre-enqueue re-read must catch it.

    The hook below patches ``AsyncSession.execute`` process-wide for the
    duration of this test and fires the concurrent cancellation exactly
    once, the first time the sweep queries ``patients`` — deterministic,
    not timing-dependent sleep/yield luck.
    """
    from unittest.mock import patch

    from sqlalchemy.ext.asyncio import AsyncSession as RealAsyncSession

    from app.database import async_session_maker
    from app.modules.agenda.service import AppointmentService

    await _clinic_settings(db_session, test_clinic)
    patient = await _patient(db_session, test_clinic)
    start = datetime.now(UTC) + timedelta(hours=12)
    appointment = await _appointment(db_session, test_clinic, patient, start)

    real_execute = RealAsyncSession.execute
    triggered = False

    async def hooked_execute(self, statement, *args, **kwargs):
        nonlocal triggered
        compiled = str(statement).lower()
        if not triggered and "patients" in compiled and "communication_messages" not in compiled:
            triggered = True
            async with async_session_maker() as other_db:
                appt = await other_db.get(Appointment, appointment.id)
                await AppointmentService.transition(other_db, appt, "cancelled", changed_by=None)
                await other_db.commit()
        return await real_execute(self, statement, *args, **kwargs)

    with patch.object(RealAsyncSession, "execute", hooked_execute):
        await process_appointment_reminders()

    rows = await _reminder_rows(db_session, test_clinic.id)
    assert rows == [], "no reminder should have been enqueued for the now-cancelled appointment"


@pytest.mark.asyncio
async def test_reassignment_mid_sweep_skips_the_stale_pre_reschedule_slot(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    """Same race, but the concurrent write is a reschedule (revision
    bump) rather than a cancellation. The sweep must not enqueue a
    reminder carrying the OLD slot's context — the next tick picks up
    the new revision/slot on its own, already covered by
    test_reschedule_into_window_gets_a_fresh_reminder above."""
    from unittest.mock import patch

    from sqlalchemy.ext.asyncio import AsyncSession as RealAsyncSession

    from app.database import async_session_maker
    from app.modules.agenda.service import AppointmentService

    await _clinic_settings(db_session, test_clinic)
    patient = await _patient(db_session, test_clinic)
    start = datetime.now(UTC) + timedelta(hours=12)
    appointment = await _appointment(db_session, test_clinic, patient, start)
    original_revision = appointment.revision

    real_execute = RealAsyncSession.execute
    triggered = False

    async def hooked_execute(self, statement, *args, **kwargs):
        nonlocal triggered
        compiled = str(statement).lower()
        if not triggered and "patients" in compiled and "communication_messages" not in compiled:
            triggered = True
            async with async_session_maker() as other_db:
                appt = await other_db.get(Appointment, appointment.id)
                new_start = start + timedelta(hours=1)
                await AppointmentService.update_appointment(
                    other_db,
                    appt,
                    {"start_time": new_start, "end_time": new_start + timedelta(hours=1)},
                    changed_by=None,
                )
                await other_db.commit()
        return await real_execute(self, statement, *args, **kwargs)

    with patch.object(RealAsyncSession, "execute", hooked_execute):
        await process_appointment_reminders()

    rows = await _reminder_rows(db_session, test_clinic.id)
    # No row carrying the stale (pre-reschedule) revision's dedup_key.
    stale_key = f"appointment_reminder:{appointment.id}:{original_revision}"
    assert all(r.dedup_key != stale_key for r in rows)


# ============================================================================
# GitHub #53 (DF-52 · B32): multiple reminder offsets per appointment
# ============================================================================


async def _clinic_settings_with_offsets(
    db: AsyncSession, clinic: Clinic, offsets: list[int]
) -> None:
    db.add(
        ClinicNotificationSettings(
            clinic_id=clinic.id,
            settings={
                "appointment_reminder": {
                    "auto_send": True,
                    "enabled": True,
                    "offsets_hours_before": offsets,
                }
            },
        )
    )
    await db.commit()


@pytest.mark.asyncio
async def test_multiple_offsets_each_produce_their_own_reminder(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    """An appointment 1 hour away qualifies for both a configured 48h
    offset and a configured 2h offset -- it must get two distinct
    reminders, not one, and not a silent "duplicate" drop."""
    await _clinic_settings_with_offsets(db_session, test_clinic, [48, 2])
    patient = await _patient(db_session, test_clinic)
    start = datetime.now(UTC) + timedelta(hours=1)
    appointment = await _appointment(db_session, test_clinic, patient, start)

    await process_appointment_reminders()

    rows = await _reminder_rows(db_session, test_clinic.id)
    keys = {r.dedup_key for r in rows}
    assert keys == {
        f"appointment_reminder:{appointment.id}:{appointment.revision}:48",
        f"appointment_reminder:{appointment.id}:{appointment.revision}:2",
    }


@pytest.mark.asyncio
async def test_single_default_offset_keeps_the_legacy_dedup_key_format(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    """A clinic that never touches offsets_hours_before must get the
    *exact* pre-#53 dedup_key (no offset suffix) -- this is what makes a
    row already queued by a pre-#53 sweep still read as "already queued"
    instead of getting duplicated the first time this code runs."""
    await _clinic_settings(db_session, test_clinic)  # hours_before: 24 default, no offsets list
    patient = await _patient(db_session, test_clinic)
    start = datetime.now(UTC) + timedelta(hours=12)
    appointment = await _appointment(db_session, test_clinic, patient, start)

    await process_appointment_reminders()

    rows = await _reminder_rows(db_session, test_clinic.id)
    assert len(rows) == 1
    assert rows[0].dedup_key == f"appointment_reminder:{appointment.id}:{appointment.revision}"


@pytest.mark.asyncio
async def test_a_single_element_offsets_list_also_keeps_the_legacy_key_format(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    """The new field with exactly one value is equivalent to the old
    scalar -- same legacy-format guarantee, regardless of which field
    the one offset came from."""
    await _clinic_settings_with_offsets(db_session, test_clinic, [24])
    patient = await _patient(db_session, test_clinic)
    start = datetime.now(UTC) + timedelta(hours=12)
    appointment = await _appointment(db_session, test_clinic, patient, start)

    await process_appointment_reminders()

    rows = await _reminder_rows(db_session, test_clinic.id)
    assert len(rows) == 1
    assert rows[0].dedup_key == f"appointment_reminder:{appointment.id}:{appointment.revision}"


@pytest.mark.asyncio
async def test_rerunning_the_sweep_fires_each_offset_exactly_once(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    await _clinic_settings_with_offsets(db_session, test_clinic, [48, 2])
    patient = await _patient(db_session, test_clinic)
    start = datetime.now(UTC) + timedelta(hours=1)
    await _appointment(db_session, test_clinic, patient, start)

    await process_appointment_reminders()
    await process_appointment_reminders()  # the normal 5-minute re-run

    rows = await _reminder_rows(db_session, test_clinic.id)
    assert len(rows) == 2, "each offset must fire exactly once across repeated sweeps"


@pytest.mark.asyncio
async def test_rescheduling_retracts_every_offsets_pending_reminder(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    """Rescheduling must cancel ALL obsolete offsets for the appointment,
    not just the first one found."""
    patient = await _patient(db_session, test_clinic)
    start = datetime.now(UTC) + timedelta(hours=5)
    appointment = await _appointment(db_session, test_clinic, patient, start)

    rows = [
        CommunicationMessage(
            clinic_id=test_clinic.id,
            channel="email",
            to_address=patient.email,
            patient_id=patient.id,
            template_key="appointment_reminder",
            status="queued",
            dedup_key=f"appointment_reminder:{appointment.id}:{appointment.revision}:{offset}",
        )
        for offset in (48, 2)
    ]
    db_session.add_all(rows)
    await db_session.commit()

    new_start = datetime.now(UTC) + timedelta(hours=20)
    appointment.start_time = new_start
    appointment.end_time = new_start + timedelta(hours=1)
    await db_session.commit()

    await NotificationHandlers.on_appointment_updated(
        {
            "clinic_id": str(test_clinic.id),
            "appointment_id": str(appointment.id),
            "patient_id": str(patient.id),
            "rescheduled": True,
        },
        db=db_session,
    )

    for row in rows:
        await db_session.refresh(row)
        assert row.status == "skipped"


@pytest.mark.asyncio
async def test_cancellation_retracts_every_offsets_pending_reminder(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    patient = await _patient(db_session, test_clinic)
    start = datetime.now(UTC) + timedelta(hours=5)
    appointment = await _appointment(db_session, test_clinic, patient, start)

    rows = [
        CommunicationMessage(
            clinic_id=test_clinic.id,
            channel="email",
            to_address=patient.email,
            patient_id=patient.id,
            template_key="appointment_reminder",
            status="queued",
            dedup_key=f"appointment_reminder:{appointment.id}:{appointment.revision}:{offset}",
        )
        for offset in (48, 2)
    ]
    db_session.add_all(rows)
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

    for row in rows:
        await db_session.refresh(row)
        assert row.status == "skipped"


@pytest.mark.asyncio
async def test_a_routine_dedup_noop_never_crashes_or_loses_other_queued_reminders(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    """Confirmed runtime defect (QA governance program, 2026-12-24):
    ``enqueue()`` legitimately returns bare ``None`` when a row with the
    same ``dedup_key`` already exists (its own documented, routine
    no-op case -- not an error). The sweep's old code logged
    ``msg.id``/``msg.channel`` unconditionally right after the
    queued/skipped branch instead of only inside the "queued" branch,
    so that routine ``None`` crashed with ``AttributeError``.

    This function processes every appointment across every clinic
    inside ONE ``try``/``except``, with a single ``db.commit()`` after
    the whole loop -- so the crash, pre-fix, didn't just fail the one
    dedup'd appointment: it silently discarded every reminder already
    queued earlier in the same tick, for every clinic processed before
    the crash point, because nothing had committed yet.

    Two appointments in the same clinic, same sweep: the first already
    has a row at the exact key this run would compute (simulating "an
    earlier run already queued this one" -- the real, routine trigger
    for ``enqueue``'s bare-``None`` return); the second is fresh and
    must still be queued, in the same tick, with no exception.

    The two appointments are staggered by an hour (both still inside
    the default 24h reminder window): ``_appointment`` resolves
    ``professional_id`` via ``_member_user_id``, and ``test_clinic``
    seeds only one member, so two appointments at the identical time
    would collide with the real ``excl_appointment_professional_overlap``
    exclusion constraint (double-booking the same professional) --
    a test-data conflict unrelated to the defect under test.
    """
    await _clinic_settings(db_session, test_clinic)
    patient_a = await _patient(db_session, test_clinic)
    patient_b = await _patient(db_session, test_clinic)
    start_a = datetime.now(UTC) + timedelta(hours=12)
    start_b = start_a + timedelta(hours=2)

    appointment_a = await _appointment(db_session, test_clinic, patient_a, start_a)
    appointment_b = await _appointment(db_session, test_clinic, patient_b, start_b)

    # Simulates "already queued by an earlier run" -- the real, routine
    # condition that makes enqueue()'s own dedup_key check return bare
    # None for appointment_a on this run.
    already_queued_key = f"appointment_reminder:{appointment_a.id}:{appointment_a.revision}"
    db_session.add(
        CommunicationMessage(
            clinic_id=test_clinic.id,
            channel="email",
            to_address=patient_a.email,
            patient_id=patient_a.id,
            template_key="appointment_reminder",
            status="queued",
            dedup_key=already_queued_key,
        )
    )
    await db_session.commit()

    # Must not raise -- pre-fix, this crashed with AttributeError on
    # appointment_a's bare-None `msg` before ever reaching
    # appointment_b or the sweep's own db.commit().
    await process_appointment_reminders()

    rows = await _reminder_rows(db_session, test_clinic.id)
    keys = [r.dedup_key for r in rows]

    # appointment_a: still exactly the one pre-existing row -- enqueue's
    # dedup no-op means this run adds nothing for it.
    assert keys.count(already_queued_key) == 1

    # appointment_b: a real, newly-queued reminder -- proving the crash
    # on appointment_a's routine None did not stop processing or roll
    # back work for the rest of the same sweep tick.
    new_key = f"appointment_reminder:{appointment_b.id}:{appointment_b.revision}"
    assert new_key in keys
