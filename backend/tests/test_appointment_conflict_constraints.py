"""Booking-conflict protection: true overlap, NULL-cabinet, cross-clinic,
and end_time > start_time guards.

Covers four confirmed defects in the pre-fix implementation (see
``docs/adr/0043-cross-clinic-practitioner-conflict.md`` and the agenda
CHANGELOG entry):

1. ``idx_appointment_slot`` only matched on identical ``start_time`` —
   two appointments for the same professional/cabinet at 09:00-10:00 and
   09:30-10:30 did not collide.
2. NULL ``cabinet_id`` bypassed the unique index entirely (Postgres
   treats ``NULL <> NULL``), so two deferred-cabinet appointments for the
   same professional at the identical slot both inserted cleanly.
3. The old index keyed on ``clinic_id``, so a professional who is a
   member of two clinics could be double-booked at the same instant in
   both.
4. No layer validated ``end_time > start_time``.

The fix: two Postgres ``EXCLUDE USING gist`` constraints —
``excl_appointment_professional_overlap`` (global, no ``clinic_id`` in
the key — this is what closes both #1 and #3 in one shot) and
``excl_appointment_cabinet_overlap`` (per-clinic, ``WHERE cabinet_id IS
NOT NULL`` — rooms are a per-clinic physical resource; NULL-cabinet
appointments are the professional constraint's job, not this one's) —
plus a ``CheckConstraint`` and a Pydantic validator for #4.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership, User
from app.core.auth.service import hash_password
from app.modules.agenda.service import AppointmentService
from app.modules.patients.models import Patient


async def _clinic(db: AsyncSession, name: str) -> Clinic:
    clinic = Clinic(
        id=uuid4(), name=name, tax_id=f"B{uuid4().hex[:6]}", address={"city": "M"}, settings={}
    )
    db.add(clinic)
    await db.flush()
    return clinic


async def _dentist(db: AsyncSession) -> User:
    dentist = User(
        id=uuid4(),
        email=f"d-{uuid4().hex[:6]}@t.c",
        password_hash=hash_password("TestPass1234"),
        first_name="Dra",
        last_name="Who",
        is_active=True,
    )
    db.add(dentist)
    await db.flush()
    return dentist


async def _member(db: AsyncSession, user_id: UUID, clinic_id: UUID) -> None:
    db.add(
        ClinicMembership(
            id=uuid4(),
            user_id=user_id,
            clinic_id=clinic_id,
            role="dentist",
            is_professional=True,
        )
    )


async def _world(db: AsyncSession) -> dict[str, UUID]:
    """One clinic, one professional, one patient."""
    clinic = await _clinic(db, "Conflict Co")
    dentist = await _dentist(db)
    patient = Patient(id=uuid4(), clinic_id=clinic.id, first_name="P", last_name="Q")
    db.add(patient)
    await db.flush()
    await _member(db, dentist.id, clinic.id)
    await db.commit()
    return {"clinic_id": clinic.id, "dentist_id": dentist.id, "patient_id": patient.id}


async def _two_clinic_world(db: AsyncSession) -> dict[str, UUID]:
    """One professional who is a member of two different clinics."""
    clinic_a = await _clinic(db, "Clinic A")
    clinic_b = await _clinic(db, "Clinic B")
    dentist = await _dentist(db)
    patient_a = Patient(id=uuid4(), clinic_id=clinic_a.id, first_name="PA", last_name="Q")
    patient_b = Patient(id=uuid4(), clinic_id=clinic_b.id, first_name="PB", last_name="Q")
    db.add_all([patient_a, patient_b])
    await db.flush()
    await _member(db, dentist.id, clinic_a.id)
    await _member(db, dentist.id, clinic_b.id)
    await db.commit()
    return {
        "clinic_a": clinic_a.id,
        "clinic_b": clinic_b.id,
        "dentist_id": dentist.id,
        "patient_a": patient_a.id,
        "patient_b": patient_b.id,
    }


async def _create(
    db: AsyncSession,
    clinic_id: UUID,
    professional_id: UUID,
    *,
    patient_id: UUID | None = None,
    start: datetime,
    end: datetime,
    cabinet_id: UUID | None = None,
):
    return await AppointmentService.create_appointment(
        db,
        clinic_id,
        {
            "patient_id": patient_id,
            "professional_id": professional_id,
            "cabinet_id": cabinet_id,
            "start_time": start,
            "end_time": end,
        },
    )


# --- Defect #1: true overlap (non-identical start_time) ----------------


@pytest.mark.asyncio
async def test_overlapping_different_start_times_rejected(db_session: AsyncSession) -> None:
    """09:00-10:00 and 09:30-10:30 for the same professional must collide,
    even though neither ``start_time`` matches the other."""
    world = await _world(db_session)
    start_a = datetime(2027, 1, 4, 9, 0, tzinfo=UTC)
    await _create(
        db_session,
        world["clinic_id"],
        world["dentist_id"],
        patient_id=world["patient_id"],
        start=start_a,
        end=start_a + timedelta(hours=1),
    )
    await db_session.commit()

    start_b = start_a + timedelta(minutes=30)
    with pytest.raises(IntegrityError):
        await _create(
            db_session,
            world["clinic_id"],
            world["dentist_id"],
            patient_id=world["patient_id"],
            start=start_b,
            end=start_b + timedelta(hours=1),
        )
    await db_session.rollback()


# --- Defect #2: NULL cabinet_id bypassed the old unique index -----------


@pytest.mark.asyncio
async def test_null_cabinet_same_slot_rejected(db_session: AsyncSession) -> None:
    """Two deferred-cabinet (``cabinet_id=None``) appointments for the same
    professional at the identical slot must still collide — the old
    unique index never fired here because Postgres treats NULL <> NULL."""
    world = await _world(db_session)
    start = datetime(2027, 1, 5, 9, 0, tzinfo=UTC)
    await _create(
        db_session,
        world["clinic_id"],
        world["dentist_id"],
        patient_id=world["patient_id"],
        start=start,
        end=start + timedelta(minutes=30),
        cabinet_id=None,
    )
    await db_session.commit()

    with pytest.raises(IntegrityError):
        await _create(
            db_session,
            world["clinic_id"],
            world["dentist_id"],
            patient_id=world["patient_id"],
            start=start,
            end=start + timedelta(minutes=30),
            cabinet_id=None,
        )
    await db_session.rollback()


# --- Defect #3: cross-clinic double-booking of a shared professional ----


@pytest.mark.asyncio
async def test_cross_clinic_double_booking_rejected(db_session: AsyncSession) -> None:
    """A dentist who belongs to two clinics cannot be booked at the same
    instant in both — the guard is global (no ``clinic_id`` in its key),
    by deliberate product decision (ADR 0043)."""
    world = await _two_clinic_world(db_session)
    start = datetime(2027, 1, 6, 9, 0, tzinfo=UTC)
    await _create(
        db_session,
        world["clinic_a"],
        world["dentist_id"],
        patient_id=world["patient_a"],
        start=start,
        end=start + timedelta(minutes=30),
    )
    await db_session.commit()

    with pytest.raises(IntegrityError):
        await _create(
            db_session,
            world["clinic_b"],
            world["dentist_id"],
            patient_id=world["patient_b"],
            start=start,
            end=start + timedelta(minutes=30),
        )
    await db_session.rollback()


# --- Defect #4: end_time > start_time ------------------------------------


@pytest.mark.asyncio
async def test_zero_duration_rejected_at_db_layer(db_session: AsyncSession) -> None:
    """Calling the service directly (bypassing Pydantic) still gets a DB
    CheckConstraint — defense in depth for #4."""
    world = await _world(db_session)
    start = datetime(2027, 1, 7, 9, 0, tzinfo=UTC)
    with pytest.raises(IntegrityError):
        await _create(
            db_session,
            world["clinic_id"],
            world["dentist_id"],
            patient_id=world["patient_id"],
            start=start,
            end=start,  # zero duration
        )
    await db_session.rollback()


@pytest.mark.asyncio
async def test_negative_duration_rejected_via_api_with_422(
    client,
    auth_headers: dict[str, str],
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    """The API layer should reject this cleanly (422), not 500 or 409."""
    dentist = await _dentist(db_session)
    await _member(db_session, dentist.id, test_clinic.id)
    await db_session.commit()

    start = datetime(2027, 1, 8, 9, 0, tzinfo=UTC)
    resp = await client.post(
        "/api/v1/agenda/appointments",
        json={
            "patient_id": str(test_patient.id),
            "professional_id": str(dentist.id),
            "start_time": start.isoformat(),
            "end_time": (start - timedelta(minutes=30)).isoformat(),
        },
        headers=auth_headers,
    )
    assert resp.status_code == 422, resp.text


@pytest.mark.asyncio
async def test_failed_reschedule_preserves_the_original_slot(
    client,
    auth_headers: dict[str, str],
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    """QA-60 (agenda): rescheduling into a slot the EXCLUDE constraint
    rejects must leave the appointment exactly where it was — both in
    the database and in what a follow-up read reports — not a
    partially-applied update. ``get_db``'s dependency rolls the session
    back on any exception the route raises (confirmed in
    ``app/database.py``), but that safety net had never actually been
    exercised by a test for this specific path before."""
    dentist = await _dentist(db_session)
    await _member(db_session, dentist.id, test_clinic.id)
    await db_session.commit()

    occupied_start = datetime(2027, 1, 11, 9, 0, tzinfo=UTC)
    create_a = await client.post(
        "/api/v1/agenda/appointments",
        json={
            "patient_id": str(test_patient.id),
            "professional_id": str(dentist.id),
            "start_time": occupied_start.isoformat(),
            "end_time": (occupied_start + timedelta(minutes=30)).isoformat(),
        },
        headers=auth_headers,
    )
    assert create_a.status_code == 201, create_a.text

    original_start = datetime(2027, 1, 11, 11, 0, tzinfo=UTC)
    original_end = original_start + timedelta(minutes=30)
    create_b = await client.post(
        "/api/v1/agenda/appointments",
        json={
            "patient_id": str(test_patient.id),
            "professional_id": str(dentist.id),
            "start_time": original_start.isoformat(),
            "end_time": original_end.isoformat(),
        },
        headers=auth_headers,
    )
    assert create_b.status_code == 201, create_b.text
    apt_b_id = create_b.json()["data"]["id"]

    # Reschedule B directly onto A's occupied slot — must be rejected.
    reschedule = await client.put(
        f"/api/v1/agenda/appointments/{apt_b_id}",
        json={
            "start_time": occupied_start.isoformat(),
            "end_time": (occupied_start + timedelta(minutes=30)).isoformat(),
        },
        headers=auth_headers,
    )
    assert reschedule.status_code == 409, reschedule.text

    # A follow-up read (fresh request, fresh session) must still show B
    # at its original slot — the failed PUT left no trace. The response
    # serializes with the clinic's own UTC offset (router._localize), not
    # necessarily "Z" — compare the actual instants, not the literal string.
    reread = await client.get(f"/api/v1/agenda/appointments/{apt_b_id}", headers=auth_headers)
    assert reread.status_code == 200, reread.text
    body = reread.json()["data"]
    assert datetime.fromisoformat(body["start_time"]) == original_start
    assert datetime.fromisoformat(body["end_time"]) == original_end


# --- Legitimate scenarios must keep working ------------------------------


@pytest.mark.asyncio
async def test_back_to_back_non_overlapping_still_works(db_session: AsyncSession) -> None:
    """[09:00,09:30) then [09:30,10:00) for the same professional is NOT
    an overlap under half-open range semantics."""
    world = await _world(db_session)
    start = datetime(2027, 1, 9, 9, 0, tzinfo=UTC)
    await _create(
        db_session,
        world["clinic_id"],
        world["dentist_id"],
        patient_id=world["patient_id"],
        start=start,
        end=start + timedelta(minutes=30),
    )
    await db_session.commit()

    apt2 = await _create(
        db_session,
        world["clinic_id"],
        world["dentist_id"],
        patient_id=world["patient_id"],
        start=start + timedelta(minutes=30),
        end=start + timedelta(minutes=60),
    )
    await db_session.commit()
    assert apt2.start_time == start + timedelta(minutes=30)


@pytest.mark.asyncio
async def test_different_professionals_same_slot_still_works(db_session: AsyncSession) -> None:
    world = await _world(db_session)
    other_dentist = await _dentist(db_session)
    await _member(db_session, other_dentist.id, world["clinic_id"])
    await db_session.commit()

    start = datetime(2027, 1, 10, 9, 0, tzinfo=UTC)
    await _create(
        db_session,
        world["clinic_id"],
        world["dentist_id"],
        patient_id=world["patient_id"],
        start=start,
        end=start + timedelta(minutes=30),
    )
    await db_session.commit()

    apt2 = await _create(
        db_session,
        world["clinic_id"],
        other_dentist.id,
        patient_id=world["patient_id"],
        start=start,
        end=start + timedelta(minutes=30),
    )
    await db_session.commit()
    assert apt2.professional_id == other_dentist.id


@pytest.mark.asyncio
async def test_null_cabinet_creation_still_freely_allowed_when_no_conflict(
    db_session: AsyncSession,
) -> None:
    """Deferred-cabinet (``cabinet_id=None``) appointments remain the
    normal, unobstructed case as long as there's no real time/professional
    conflict (issue #51 is unaffected by this fix)."""
    world = await _world(db_session)
    start = datetime(2027, 1, 11, 9, 0, tzinfo=UTC)
    apt = await _create(
        db_session,
        world["clinic_id"],
        world["dentist_id"],
        patient_id=world["patient_id"],
        start=start,
        end=start + timedelta(minutes=30),
        cabinet_id=None,
    )
    await db_session.commit()
    assert apt.cabinet_id is None

    apt2 = await _create(
        db_session,
        world["clinic_id"],
        world["dentist_id"],
        patient_id=world["patient_id"],
        start=start + timedelta(hours=2),
        end=start + timedelta(hours=2, minutes=30),
        cabinet_id=None,
    )
    await db_session.commit()
    assert apt2.cabinet_id is None


@pytest.mark.asyncio
async def test_different_clinics_different_professionals_same_slot_still_works(
    db_session: AsyncSession,
) -> None:
    """Sanity check: the global professional guard must not over-reach and
    block two entirely unrelated professionals in different clinics."""
    world = await _two_clinic_world(db_session)
    other_dentist = await _dentist(db_session)
    await _member(db_session, other_dentist.id, world["clinic_b"])
    await db_session.commit()

    start = datetime(2027, 1, 12, 9, 0, tzinfo=UTC)
    await _create(
        db_session,
        world["clinic_a"],
        world["dentist_id"],
        patient_id=world["patient_a"],
        start=start,
        end=start + timedelta(minutes=30),
    )
    await db_session.commit()

    apt2 = await _create(
        db_session,
        world["clinic_b"],
        other_dentist.id,
        patient_id=world["patient_b"],
        start=start,
        end=start + timedelta(minutes=30),
    )
    await db_session.commit()
    assert apt2.clinic_id == world["clinic_b"]
