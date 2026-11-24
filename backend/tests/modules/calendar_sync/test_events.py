"""CalendarSyncHandlers: agenda event payloads -> pending outbox rows.

Verifies the ADR 0019 contract split documented in events.py:
`appointment.scheduled`/`.cancelled` are transactional (take `db=`),
`appointment.updated` is own-session (no `db=`, opens its own session).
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
async def test_on_appointment_updated_is_own_session(db_session, test_clinic):
    """No `db=` kwarg accepted — this handler must open its own session."""
    user = await _make_user(db_session, test_clinic.id)
    connection = await _connected_connection(db_session, test_clinic.id, user.id)
    appt = await _appointment(db_session, test_clinic.id, user.id)

    await CalendarSyncHandlers.on_appointment_updated(
        {
            "appointment_id": str(appt.id),
            "clinic_id": str(test_clinic.id),
            "professional_id": str(user.id),
        }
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
        }
    )

    mapping = (await db_session.execute(select(CalendarEventMapping))).scalar_one()
    assert mapping.connection_id == connection.id
    assert mapping.sync_status == "pending"


@pytest.mark.asyncio
async def test_malformed_payload_is_swallowed_not_raised(db_session, test_clinic):
    # Missing required keys — must log and return, never raise, so a
    # malformed event never fails the publisher's own transaction.
    await CalendarSyncHandlers.on_appointment_scheduled({"clinic_id": "not-a-uuid"}, db=db_session)
    await CalendarSyncHandlers.on_appointment_updated({})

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
