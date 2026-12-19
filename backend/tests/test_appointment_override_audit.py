"""Working-hours override audit trail.

AppointmentModal.vue's confirm() dialog (replacing the old
window.confirm()) is the only gate for "outside working hours" — by
design, it stays a frontend-advisory warning, not a server-side rule
(see agenda/service.py:reject_if_start_in_past's own docstring for why
agenda can't hard-check schedules' hours). What was missing: no record
that an override happened at all. outside_hours_override/override_reason
close that — AppointmentService.create_appointment pops them (not real
Appointment columns) and folds them into the appointment.scheduled
event payload, which activity_journal's generic transactional handler
already stores in full — no activity_journal changes needed for the
CREATE path.

**GitHub #82 (DF-81):** the RESCHEDULE path was a real gap the above
paragraph didn't cover — update_appointment also pops and folds the same
two fields into appointment.updated's payload, but activity_journal
didn't subscribe to that event at all (it was excluded as non-
transactional). A visit moved outside hours after booking left no audit
trail of who authorized it or why — only the original create was ever
journaled. Closed by GitHub #70 (DF-69) making appointment.updated's one
publish site pass `db=db` unconditionally, which let activity_journal
subscribe to it (see that module's `__init__.py`/events.md); this file's
`test_override_on_reschedule_lands_in_the_activity_journal` below covers
the now-closed gap.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, User
from app.core.auth.service import hash_password
from app.modules.activity_journal.models import ActivityJournalEntry
from app.modules.agenda.models import Cabinet
from app.modules.agenda.service import AppointmentService
from app.modules.patients.models import Patient


async def _world(db: AsyncSession) -> dict[str, UUID]:
    clinic = Clinic(
        id=uuid4(),
        name="Override Test Clinic",
        tax_id=f"B{uuid4().hex[:8]}",
        timezone="UTC",
        settings={},
    )
    professional = User(
        id=uuid4(),
        email=f"dentist-{uuid4().hex[:8]}@test.clinic",
        password_hash=hash_password("TestPass1234"),
        first_name="Override",
        last_name="Dentist",
        is_active=True,
    )
    patient = Patient(id=uuid4(), clinic_id=clinic.id, first_name="Override", last_name="Patient")
    cabinet = Cabinet(id=uuid4(), clinic_id=clinic.id, name="Room 1", color="#000000")
    db.add_all([clinic, professional, patient, cabinet])
    await db.flush()
    return {
        "clinic_id": clinic.id,
        "professional_id": professional.id,
        "patient_id": patient.id,
        "cabinet_id": cabinet.id,
    }


def _future_appointment_data(world: dict[str, UUID]) -> dict:
    start = datetime.now(UTC).replace(tzinfo=None) + timedelta(days=1)
    return {
        "patient_id": world["patient_id"],
        "professional_id": world["professional_id"],
        "cabinet_id": world["cabinet_id"],
        "start_time": start,
        "end_time": start + timedelta(minutes=30),
    }


@pytest.mark.asyncio
async def test_override_flag_and_reason_land_in_the_activity_journal(
    db_session: AsyncSession,
) -> None:
    world = await _world(db_session)
    data = {
        **_future_appointment_data(world),
        "outside_hours_override": True,
        "override_reason": "Patient requested an early slot before opening.",
    }

    appointment = await AppointmentService.create_appointment(db_session, world["clinic_id"], data)

    rows = (
        (
            await db_session.execute(
                select(ActivityJournalEntry).where(
                    ActivityJournalEntry.event_type == "appointment.scheduled",
                    ActivityJournalEntry.source_entity_id == appointment.id,
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 1
    payload = rows[0].payload
    assert payload["outside_hours_override"] is True
    assert payload["override_reason"] == "Patient requested an early slot before opening."


@pytest.mark.asyncio
async def test_ordinary_appointment_without_override_is_not_flagged(
    db_session: AsyncSession,
) -> None:
    world = await _world(db_session)
    appointment = await AppointmentService.create_appointment(
        db_session, world["clinic_id"], _future_appointment_data(world)
    )

    rows = (
        (
            await db_session.execute(
                select(ActivityJournalEntry).where(
                    ActivityJournalEntry.event_type == "appointment.scheduled",
                    ActivityJournalEntry.source_entity_id == appointment.id,
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 1
    payload = rows[0].payload
    assert payload["outside_hours_override"] is False
    assert payload["override_reason"] is None


@pytest.mark.asyncio
async def test_override_on_reschedule_lands_in_the_activity_journal(
    db_session: AsyncSession,
) -> None:
    """GitHub #82 (DF-81): a reschedule carrying a confirmed override must
    produce its own activity_journal entry — distinct from the create
    entry — including the actor (`changed_by`) and the reason."""
    world = await _world(db_session)
    appointment = await AppointmentService.create_appointment(
        db_session, world["clinic_id"], _future_appointment_data(world)
    )

    new_start = (datetime.now(UTC).replace(tzinfo=None) + timedelta(days=2)).replace(
        minute=0, second=0, microsecond=0
    )
    await AppointmentService.update_appointment(
        db_session,
        appointment,
        {
            "start_time": new_start,
            "end_time": new_start + timedelta(minutes=30),
            "outside_hours_override": True,
            "override_reason": "Clinic closing early; patient agreed to an earlier slot.",
        },
        changed_by=world["professional_id"],
    )

    rows = (
        (
            await db_session.execute(
                select(ActivityJournalEntry).where(
                    ActivityJournalEntry.event_type == "appointment.updated",
                    ActivityJournalEntry.source_entity_id == appointment.id,
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 1
    entry = rows[0]
    assert entry.actor_id == world["professional_id"]
    payload = entry.payload
    assert payload["rescheduled"] is True
    assert payload["outside_hours_override"] is True
    assert (
        payload["override_reason"] == "Clinic closing early; patient agreed to an earlier slot."
    )

    # The original create entry is untouched — this is a second, separate
    # entry, not a mutation of the first.
    create_rows = (
        (
            await db_session.execute(
                select(ActivityJournalEntry).where(
                    ActivityJournalEntry.event_type == "appointment.scheduled",
                    ActivityJournalEntry.source_entity_id == appointment.id,
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(create_rows) == 1


@pytest.mark.asyncio
async def test_ordinary_reschedule_without_override_is_not_flagged_in_the_journal(
    db_session: AsyncSession,
) -> None:
    """An ordinary reschedule (no override) still gets journaled — just
    without the override fields — so the audit trail distinguishes a
    confirmed exception from a routine time change."""
    world = await _world(db_session)
    appointment = await AppointmentService.create_appointment(
        db_session, world["clinic_id"], _future_appointment_data(world)
    )

    new_start = (datetime.now(UTC).replace(tzinfo=None) + timedelta(days=2)).replace(
        minute=0, second=0, microsecond=0
    )
    await AppointmentService.update_appointment(
        db_session,
        appointment,
        {"start_time": new_start, "end_time": new_start + timedelta(minutes=30)},
        changed_by=world["professional_id"],
    )

    rows = (
        (
            await db_session.execute(
                select(ActivityJournalEntry).where(
                    ActivityJournalEntry.event_type == "appointment.updated",
                    ActivityJournalEntry.source_entity_id == appointment.id,
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 1
    payload = rows[0].payload
    assert payload["rescheduled"] is True
    assert "outside_hours_override" not in payload
    assert "override_reason" not in payload


@pytest.mark.asyncio
async def test_outside_hours_override_is_not_a_real_appointment_column(
    db_session: AsyncSession,
) -> None:
    """The two fields are audit-only — popped from ``data`` before the
    Appointment(**data) construction. If a future refactor accidentally
    stops popping them, this raises TypeError (unexpected keyword
    argument) instead of silently succeeding."""
    world = await _world(db_session)
    data = {
        **_future_appointment_data(world),
        "outside_hours_override": True,
        "override_reason": "test",
    }
    appointment = await AppointmentService.create_appointment(db_session, world["clinic_id"], data)
    assert not hasattr(appointment, "outside_hours_override")
