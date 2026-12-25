"""GitHub #59: staff arrival alert on ``appointment.checked_in``.

Same pattern as ``test_b34_handlers.py`` / ``test_handler_tenant_scope.py``:
monkeypatch ``NotificationGateway.enqueue`` to a recorder rather than
exercising the full consent/channel-resolution path (covered elsewhere),
and pin this handler's own contract — who gets notified, who doesn't, and
that the recipient's clinic is respected.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership, User
from app.core.auth.service import hash_password
from app.modules.agenda.models import Appointment
from app.modules.notifications.gateway import NotificationGateway
from app.modules.notifications.handlers import NotificationHandlers
from app.modules.patients.models import Patient


def _record_enqueues(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    calls: list[dict] = []

    async def fake_enqueue(**kwargs: object) -> None:
        calls.append(kwargs)

    monkeypatch.setattr(NotificationGateway, "enqueue", staticmethod(fake_enqueue))
    return calls


async def _receptionist(db: AsyncSession, clinic: Clinic) -> User:
    user = User(
        id=uuid4(),
        email=f"r-{uuid4().hex[:6]}@t.c",
        password_hash=hash_password("TestPass1234"),
        first_name="Rita",
        last_name="Reception",
        is_active=True,
    )
    db.add(user)
    await db.flush()
    db.add(ClinicMembership(id=uuid4(), user_id=user.id, clinic_id=clinic.id, role="receptionist"))
    await db.flush()
    return user


async def _dentist(db: AsyncSession) -> User:
    user = User(
        id=uuid4(),
        email=f"d-{uuid4().hex[:6]}@t.c",
        password_hash=hash_password("TestPass1234"),
        first_name="Dana",
        last_name="Dentist",
        is_active=True,
    )
    db.add(user)
    await db.flush()
    return user


async def _admin_user_id(db: AsyncSession, clinic: Clinic) -> UUID:
    """The ``test_clinic`` fixture's own admin ClinicMembership — every
    test implicitly has this recipient as a candidate too, since the
    handler alerts every active admin/receptionist, not just a
    test-created one."""
    return (
        await db.execute(
            select(ClinicMembership.user_id).where(
                ClinicMembership.clinic_id == clinic.id, ClinicMembership.role == "admin"
            )
        )
    ).scalar_one()


async def _patient(db: AsyncSession, clinic: Clinic) -> Patient:
    patient = Patient(
        id=uuid4(), clinic_id=clinic.id, first_name="Ahmad", last_name="Hassan", status="active"
    )
    db.add(patient)
    await db.flush()
    return patient


async def _checked_in_appointment(
    db: AsyncSession,
    clinic: Clinic,
    professional_id: UUID,
    patient_id: UUID | None,
) -> Appointment:
    start = datetime.now(UTC) + timedelta(minutes=5)
    apt = Appointment(
        id=uuid4(),
        clinic_id=clinic.id,
        patient_id=patient_id,
        professional_id=professional_id,
        cabinet=None,
        start_time=start,
        end_time=start + timedelta(minutes=30),
        status="checked_in",
    )
    db.add(apt)
    await db.flush()
    return apt


@pytest.mark.asyncio
async def test_alerts_assigned_doctor_and_receptionist(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
) -> None:
    dentist = await _dentist(db_session)
    receptionist = await _receptionist(db_session, test_clinic)
    patient = await _patient(db_session, test_clinic)
    apt = await _checked_in_appointment(db_session, test_clinic, dentist.id, patient.id)
    await db_session.commit()
    calls = _record_enqueues(monkeypatch)

    await NotificationHandlers.on_appointment_checked_in(
        {
            "clinic_id": str(test_clinic.id),
            "appointment_id": str(apt.id),
            "patient_id": str(patient.id),
            "changed_by": None,
        },
        db=db_session,
    )

    recipients = {c["recipient_user_id"] for c in calls}
    # dentist + receptionist + the test_clinic fixture's own admin member.
    assert dentist.id in recipients
    assert receptionist.id in recipients
    for call in calls:
        assert call["channels"] == ["push"]
        assert call["notification_type"] == "appointment_checked_in"
        assert call["dedup_key"] == f"appointment_checked_in:{apt.id}:{call['recipient_user_id']}"
        assert "Ahmad Hassan" in call["body_text"]


@pytest.mark.asyncio
async def test_actor_excluded_from_their_own_alert(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The receptionist who performed the manual check-in must not get a
    redundant alert for their own action (ticket's "no duplicate
    notification" requirement)."""
    dentist = await _dentist(db_session)
    receptionist = await _receptionist(db_session, test_clinic)
    patient = await _patient(db_session, test_clinic)
    apt = await _checked_in_appointment(db_session, test_clinic, dentist.id, patient.id)
    await db_session.commit()
    calls = _record_enqueues(monkeypatch)

    await NotificationHandlers.on_appointment_checked_in(
        {
            "clinic_id": str(test_clinic.id),
            "appointment_id": str(apt.id),
            "patient_id": str(patient.id),
            "changed_by": str(receptionist.id),
        },
        db=db_session,
    )

    recipients = {c["recipient_user_id"] for c in calls}
    assert receptionist.id not in recipients
    assert dentist.id in recipients


@pytest.mark.asyncio
async def test_actor_is_the_only_recipient_means_no_alert_sent(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A solo practitioner (admin + assigned professional in one person)
    checks their own patient in themselves — the only recipient is the
    actor, so nothing should be enqueued at all."""
    admin_id = await _admin_user_id(db_session, test_clinic)
    patient = await _patient(db_session, test_clinic)
    apt = await _checked_in_appointment(db_session, test_clinic, admin_id, patient.id)
    await db_session.commit()
    calls = _record_enqueues(monkeypatch)

    await NotificationHandlers.on_appointment_checked_in(
        {
            "clinic_id": str(test_clinic.id),
            "appointment_id": str(apt.id),
            "patient_id": str(patient.id),
            "changed_by": str(admin_id),
        },
        db=db_session,
    )

    assert calls == []


@pytest.mark.asyncio
async def test_never_alerts_a_receptionist_in_another_clinic(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
) -> None:
    other_clinic = Clinic(
        id=uuid4(), name="Other Clinic", tax_id="B00000002", timezone="Europe/Madrid"
    )
    db_session.add(other_clinic)
    await db_session.flush()
    other_receptionist = await _receptionist(db_session, other_clinic)

    dentist = await _dentist(db_session)
    patient = await _patient(db_session, test_clinic)
    apt = await _checked_in_appointment(db_session, test_clinic, dentist.id, patient.id)
    await db_session.commit()
    calls = _record_enqueues(monkeypatch)

    await NotificationHandlers.on_appointment_checked_in(
        {
            "clinic_id": str(test_clinic.id),
            "appointment_id": str(apt.id),
            "patient_id": str(patient.id),
            "changed_by": None,
        },
        db=db_session,
    )

    recipients = {c["recipient_user_id"] for c in calls}
    assert other_receptionist.id not in recipients


@pytest.mark.asyncio
async def test_no_patient_record_falls_back_to_generic_label(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
) -> None:
    dentist = await _dentist(db_session)
    apt = await _checked_in_appointment(db_session, test_clinic, dentist.id, None)
    await db_session.commit()
    calls = _record_enqueues(monkeypatch)

    await NotificationHandlers.on_appointment_checked_in(
        {
            "clinic_id": str(test_clinic.id),
            "appointment_id": str(apt.id),
            "patient_id": None,
            "changed_by": None,
        },
        db=db_session,
    )

    assert calls, "doctor + fixture admin should still be alerted"
    assert all("A patient" in c["body_text"] for c in calls)


@pytest.mark.asyncio
async def test_no_longer_checked_in_skips_alert_entirely(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Defense in depth alongside transition()'s own AlreadyInStateError
    guard: if the appointment moved on before this handler ran, re-reading
    the live row (not trusting the event payload's snapshot) must not
    alert anyone about a stale state."""
    dentist = await _dentist(db_session)
    patient = await _patient(db_session, test_clinic)
    apt = await _checked_in_appointment(db_session, test_clinic, dentist.id, patient.id)
    apt.status = "in_treatment"
    await db_session.commit()
    calls = _record_enqueues(monkeypatch)

    await NotificationHandlers.on_appointment_checked_in(
        {
            "clinic_id": str(test_clinic.id),
            "appointment_id": str(apt.id),
            "patient_id": str(patient.id),
            "changed_by": None,
        },
        db=db_session,
    )

    assert calls == []
