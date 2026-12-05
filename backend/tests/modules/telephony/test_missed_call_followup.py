"""Phase 5 "Telephony missed-call follow-up" — the ADR 0003 extensibility
point (call.missed) this module's own docs flagged as unused, now
subscribed: a matched missed call creates a claimable staff task,
assigned to the clinic's longest-standing admin so the existing
staff_task.created -> email wiring (B34) also fires.

Uses a manually-created ``Clinic`` (not the ``test_clinic`` fixture,
which already seeds its own admin membership) so these tests control
the admin-membership state precisely, including the "no admin at all"
edge case the fixture's clinic can never reach.
"""

from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership, User
from app.core.auth.service import hash_password
from app.core.events import EventType
from app.modules.patients.models import Patient
from app.modules.staff_tasks.models import StaffTask
from app.modules.telephony.handlers import on_call_missed


async def _clinic(db) -> Clinic:
    clinic = Clinic(
        id=uuid4(),
        name="Missed Call Clinic",
        tax_id=f"B{uuid4().hex[:8]}",
        address={"street": "Calle Test", "city": "Madrid"},
        settings={"slot_duration_min": 15},
    )
    db.add(clinic)
    await db.commit()
    return clinic


async def _admin(db, clinic_id) -> User:
    user = User(
        email=f"admin-{uuid4().hex[:8]}@test.clinic",
        password_hash=hash_password("TestPass1234"),
        first_name="Admin",
        last_name="User",
        is_active=True,
    )
    db.add(user)
    await db.flush()
    db.add(ClinicMembership(user_id=user.id, clinic_id=clinic_id, role="admin"))
    await db.commit()
    return user


async def _patient(db, clinic_id, *, phone="+34600112233") -> Patient:
    p = Patient(clinic_id=clinic_id, first_name="Ana", last_name="García", phone=phone)
    db.add(p)
    await db.commit()
    await db.refresh(p)
    return p


@pytest.mark.asyncio
async def test_matched_missed_call_creates_assigned_task(db_session: AsyncSession):
    clinic = await _clinic(db_session)
    admin = await _admin(db_session, clinic.id)
    patient = await _patient(db_session, clinic.id)

    await on_call_missed(
        {
            "clinic_id": str(clinic.id),
            "patient_id": str(patient.id),
            "from_number": "+34600112233",
            "call_log_id": str(uuid4()),
        },
        db=db_session,
    )
    await db_session.commit()

    rows = (
        (await db_session.execute(select(StaffTask).where(StaffTask.clinic_id == clinic.id)))
        .scalars()
        .all()
    )
    assert len(rows) == 1
    assert "García" in rows[0].title
    assert rows[0].assignee_id == admin.id
    assert rows[0].priority == "high"
    assert rows[0].status == "open"


@pytest.mark.asyncio
async def test_unmatched_missed_call_creates_no_task(db_session: AsyncSession):
    clinic = await _clinic(db_session)

    await on_call_missed(
        {
            "clinic_id": str(clinic.id),
            "patient_id": None,
            "from_number": "+34600112233",
            "call_log_id": str(uuid4()),
        },
        db=db_session,
    )
    await db_session.commit()

    rows = (
        (await db_session.execute(select(StaffTask).where(StaffTask.clinic_id == clinic.id)))
        .scalars()
        .all()
    )
    assert rows == []


@pytest.mark.asyncio
async def test_task_unassigned_when_no_admin_exists(db_session: AsyncSession):
    clinic = await _clinic(db_session)
    patient = await _patient(db_session, clinic.id)

    await on_call_missed(
        {
            "clinic_id": str(clinic.id),
            "patient_id": str(patient.id),
            "from_number": "+34600112233",
            "call_log_id": str(uuid4()),
        },
        db=db_session,
    )
    await db_session.commit()

    row = (
        await db_session.execute(select(StaffTask).where(StaffTask.clinic_id == clinic.id))
    ).scalar_one()
    assert row.assignee_id is None


@pytest.mark.asyncio
async def test_assigns_the_longest_standing_admin_when_several_exist(db_session: AsyncSession):
    clinic = await _clinic(db_session)
    first_admin = await _admin(db_session, clinic.id)
    await _admin(db_session, clinic.id)
    patient = await _patient(db_session, clinic.id)

    await on_call_missed(
        {
            "clinic_id": str(clinic.id),
            "patient_id": str(patient.id),
            "from_number": "+34600112233",
            "call_log_id": str(uuid4()),
        },
        db=db_session,
    )
    await db_session.commit()

    row = (
        await db_session.execute(select(StaffTask).where(StaffTask.clinic_id == clinic.id))
    ).scalar_one()
    assert row.assignee_id == first_admin.id


@pytest.mark.asyncio
async def test_full_ingest_to_task_round_trip_via_event_bus(db_session: AsyncSession):
    """End-to-end: a real call.missed publish (not a direct handler call)
    reaches the subscribed handler and creates the task. No manual
    event_bus.subscribe here — the module's own get_event_handlers() is
    already mounted globally for the whole test session (conftest's
    mount_modules(app, register_discovered())), so subscribing again
    would double-fire the handler."""
    from app.core.email.encryption import encrypt_password
    from app.modules.telephony.models import TelephonySettings
    from app.modules.telephony.service import TelephonyService

    clinic = await _clinic(db_session)
    await _admin(db_session, clinic.id)
    patient = await _patient(db_session, clinic.id)

    settings = TelephonySettings(
        clinic_id=clinic.id,
        signing_secret_encrypted=encrypt_password("tel_secret"),
        default_country="ES",
        is_active=True,
    )
    db_session.add(settings)
    await db_session.commit()

    await TelephonyService.ingest_event(
        db_session,
        settings,
        {
            "event": "call.ringing",
            "call_id": "c-followup-1",
            "from_number": "+34600112233",
            "direction": "inbound",
        },
    )
    await TelephonyService.ingest_event(
        db_session,
        settings,
        {"event": "call.ended", "call_id": "c-followup-1"},
    )
    await db_session.commit()

    row = (
        await db_session.execute(select(StaffTask).where(StaffTask.clinic_id == clinic.id))
    ).scalar_one()
    assert patient.first_name in row.title


def test_handler_is_registered_for_call_missed():
    """Guards against the registration itself silently going stale."""
    from app.modules.telephony import TelephonyModule

    handlers = TelephonyModule().get_event_handlers()
    assert handlers[EventType.CALL_MISSED] is on_call_missed
