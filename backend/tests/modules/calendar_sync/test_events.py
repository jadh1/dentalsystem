"""CalendarSyncHandlers: agenda event payloads -> pending outbox rows.

Verifies the ADR 0019 contract documented in events.py: all four handlers
(`appointment.scheduled`/`.cancelled`/`.updated`/`.status_changed`) are
transactional (take `db=`), reusing the publisher's own session. GitHub
#70 (DF-69) corrected `.updated`/`.status_changed` from own-session to
transactional — an own-session handler raced the publisher's eventual
commit and could read a just-reassigned appointment's PREVIOUS
professional_id.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.auth.models import ClinicMembership, User
from app.modules.agenda.models import Appointment
from app.modules.calendar_sync.events import CalendarSyncHandlers
from app.modules.calendar_sync.models import CalendarConnection, CalendarEventMapping


async def _make_user(db, clinic_id) -> User:
    user = User(
        email=f"staff-{uuid4().hex[:8]}@test.clinic",
        password_hash="not-a-real-hash",
        first_name="Staff",
        last_name="Member",
    )
    db.add(user)
    await db.flush()
    db.add(ClinicMembership(user_id=user.id, clinic_id=clinic_id, role="dentist"))
    await db.commit()
    return user


async def _connected_connection(db, clinic_id, user_id) -> CalendarConnection:
    connection = CalendarConnection(
        clinic_id=clinic_id,
        user_id=user_id,
        provider="google",
        status="connected",
        access_token_encrypted="x",
        refresh_token_encrypted="y",
        external_calendar_id="primary",
    )
    db.add(connection)
    await db.commit()
    return connection


async def _appointment(db, clinic_id, professional_id) -> Appointment:
    appt = Appointment(
        id=uuid4(),
        clinic_id=clinic_id,
        professional_id=professional_id,
        start_time=datetime(2026, 12, 1, 9, 0, tzinfo=UTC),
        end_time=datetime(2026, 12, 1, 9, 30, tzinfo=UTC),
        status="scheduled",
    )
    db.add(appt)
    await db.commit()
    return appt


@pytest.mark.asyncio
async def test_on_appointment_scheduled_marks_pending(db_session, test_clinic):
    user = await _make_user(db_session, test_clinic.id)
    connection = await _connected_connection(db_session, test_clinic.id, user.id)
    appt = await _appointment(db_session, test_clinic.id, user.id)

    await CalendarSyncHandlers.on_appointment_scheduled(
        {
            "appointment_id": str(appt.id),
            "clinic_id": str(test_clinic.id),
            "professional_id": str(user.id),
        },
        db=db_session,
    )
    await db_session.commit()

    mapping = (await db_session.execute(select(CalendarEventMapping))).scalar_one()
    assert mapping.connection_id == connection.id
    assert mapping.sync_status == "pending"


@pytest.mark.asyncio
async def test_on_appointment_cancelled_marks_pending(db_session, test_clinic):
    user = await _make_user(db_session, test_clinic.id)
    await _connected_connection(db_session, test_clinic.id, user.id)
    appt = await _appointment(db_session, test_clinic.id, user.id)

    await CalendarSyncHandlers.on_appointment_cancelled(
        {
            "appointment_id": str(appt.id),
            "clinic_id": str(test_clinic.id),
            "professional_id": str(user.id),
        },
        db=db_session,
    )
    await db_session.commit()

    mapping = (await db_session.execute(select(CalendarEventMapping))).scalar_one()
    assert mapping.sync_status == "pending"


@pytest.mark.asyncio
async def test_on_appointment_updated_is_transactional(db_session, test_clinic):
    """GitHub #70 (DF-69): requires `db=` — reuses the publisher's own
    session rather than opening an independent one, so it can see a
    same-transaction, not-yet-committed field change."""
    user = await _make_user(db_session, test_clinic.id)
    connection = await _connected_connection(db_session, test_clinic.id, user.id)
    appt = await _appointment(db_session, test_clinic.id, user.id)

    await CalendarSyncHandlers.on_appointment_updated(
        {
            "appointment_id": str(appt.id),
            "clinic_id": str(test_clinic.id),
            "professional_id": str(user.id),
        },
        db=db_session,
    )

    mapping = (await db_session.execute(select(CalendarEventMapping))).scalar_one()
    assert mapping.connection_id == connection.id
    assert mapping.sync_status == "pending"


@pytest.mark.asyncio
async def test_on_appointment_updated_handles_the_real_agenda_payload_shape(
    db_session, test_clinic
):
    """``agenda/service.py``'s actual ``appointment.updated`` publish call
    (the pure-reschedule path, no status change) sends only
    ``appointment_id``/``clinic_id``/``patient_id`` — no ``professional_id``.
    A handler that required it from the payload would silently no-op on
    every reschedule. ``professional_id`` must come from the live
    ``Appointment`` row instead."""
    user = await _make_user(db_session, test_clinic.id)
    connection = await _connected_connection(db_session, test_clinic.id, user.id)
    appt = await _appointment(db_session, test_clinic.id, user.id)

    await CalendarSyncHandlers.on_appointment_updated(
        {
            "appointment_id": str(appt.id),
            "clinic_id": str(test_clinic.id),
            "patient_id": None,
        },
        db=db_session,
    )

    mapping = (await db_session.execute(select(CalendarEventMapping))).scalar_one()
    assert mapping.connection_id == connection.id
    assert mapping.sync_status == "pending"


@pytest.mark.asyncio
async def test_on_appointment_status_changed_marks_pending(db_session, test_clinic):
    """GitHub #71 (DF-70): a request that submits a new start_time and a
    status change together only ever publishes the generic
    appointment.status_changed event — appointment.updated never fires
    for it — so this module must react to status_changed too, using the
    same live-row professional_id lookup as on_appointment_updated."""
    user = await _make_user(db_session, test_clinic.id)
    connection = await _connected_connection(db_session, test_clinic.id, user.id)
    appt = await _appointment(db_session, test_clinic.id, user.id)

    await CalendarSyncHandlers.on_appointment_status_changed(
        {
            "appointment_id": str(appt.id),
            "clinic_id": str(test_clinic.id),
            "patient_id": None,
        },
        db=db_session,
    )

    mapping = (await db_session.execute(select(CalendarEventMapping))).scalar_one()
    assert mapping.connection_id == connection.id
    assert mapping.sync_status == "pending"


@pytest.mark.asyncio
async def test_reschedule_combined_with_confirmation_still_queues_the_new_time(
    db_session, test_clinic
):
    """End-to-end through the real publisher: update_appointment's
    transition() branch (requested_status != current status) used to
    publish only status_changed/confirmed — never appointment.updated —
    so a reschedule submitted in the same request as a confirmation
    left the provider showing the old slot. Drives the actual
    agenda.service.AppointmentService.update_appointment path, not a
    synthetic payload, to prove the real publisher now reaches this
    module for this exact combination."""
    from app.modules.agenda.service import AppointmentService

    user = await _make_user(db_session, test_clinic.id)
    await _connected_connection(db_session, test_clinic.id, user.id)
    appt = await _appointment(db_session, test_clinic.id, user.id)
    await CalendarSyncHandlers.on_appointment_scheduled(
        {
            "appointment_id": str(appt.id),
            "clinic_id": str(test_clinic.id),
            "professional_id": str(user.id),
        },
        db=db_session,
    )
    await db_session.commit()
    mapping = (await db_session.execute(select(CalendarEventMapping))).scalar_one()
    mapping.sync_status = "synced"
    mapping.external_event_id = "ext-1"
    await db_session.commit()

    await AppointmentService.update_appointment(
        db_session,
        appt,
        {
            "start_time": datetime(2026, 12, 1, 14, 0, tzinfo=UTC),
            "end_time": datetime(2026, 12, 1, 14, 30, tzinfo=UTC),
            "status": "confirmed",
        },
    )
    await db_session.commit()

    await db_session.refresh(mapping)
    assert mapping.sync_status == "pending"


@pytest.mark.asyncio
async def test_reassignment_queues_the_new_professional_before_any_commit(db_session, test_clinic):
    """GitHub #70 (DF-69): before this fix, `appointment.updated` was
    handled own-session — a fresh, independent connection that, under
    READ COMMITTED, could only see the appointment's PREVIOUSLY committed
    `professional_id`. `AppointmentService.update_appointment` flushes the
    reassignment but does not commit before publishing, so the old
    handler would reconcile against the OLD professional only: never
    discovering the NEW professional's connection at all, leaving them
    with no mapping and nothing synced.

    Drives the real publisher end-to-end and checks the outcome with NO
    intervening commit — exactly the window the bug lived in. Reusing the
    publisher's own session (this fix) means the reconciliation query
    sees the just-flushed `professional_id` immediately, no commit
    required."""
    from app.modules.agenda.service import AppointmentService

    old_professional = await _make_user(db_session, test_clinic.id)
    new_professional = await _make_user(db_session, test_clinic.id)
    await _connected_connection(db_session, test_clinic.id, old_professional.id)
    new_connection = await _connected_connection(db_session, test_clinic.id, new_professional.id)
    appt = await _appointment(db_session, test_clinic.id, old_professional.id)

    await CalendarSyncHandlers.on_appointment_scheduled(
        {
            "appointment_id": str(appt.id),
            "clinic_id": str(test_clinic.id),
            "professional_id": str(old_professional.id),
        },
        db=db_session,
    )
    await db_session.commit()
    old_mapping = (await db_session.execute(select(CalendarEventMapping))).scalar_one()
    old_mapping.sync_status = "synced"
    old_mapping.external_event_id = "ext-old"
    await db_session.commit()

    # Reassign — no commit after this call. If the handler races the
    # commit (the old bug), the query below finds nothing for the new
    # professional's connection.
    await AppointmentService.update_appointment(
        db_session,
        appt,
        {"professional_id": new_professional.id},
    )

    new_mapping = (
        await db_session.execute(
            select(CalendarEventMapping).where(
                CalendarEventMapping.connection_id == new_connection.id
            )
        )
    ).scalar_one()
    assert new_mapping.sync_status == "pending"


@pytest.mark.asyncio
async def test_malformed_payload_is_swallowed_not_raised(db_session, test_clinic):
    # Missing required keys — must log and return, never raise, so a
    # malformed event never fails the publisher's own transaction.
    await CalendarSyncHandlers.on_appointment_scheduled({"clinic_id": "not-a-uuid"}, db=db_session)
    await CalendarSyncHandlers.on_appointment_updated({}, db=db_session)

    rows = (await db_session.execute(select(CalendarEventMapping))).scalars().all()
    assert rows == []


@pytest.mark.asyncio
async def test_no_connection_means_no_mapping(db_session, test_clinic):
    user = await _make_user(db_session, test_clinic.id)
    appt = await _appointment(db_session, test_clinic.id, user.id)

    await CalendarSyncHandlers.on_appointment_scheduled(
        {
            "appointment_id": str(appt.id),
            "clinic_id": str(test_clinic.id),
            "professional_id": str(user.id),
        },
        db=db_session,
    )
    await db_session.commit()

    rows = (await db_session.execute(select(CalendarEventMapping))).scalars().all()
    assert rows == []
