"""Task 13: end-to-end verification of Tasks 1-12's duplicate/race-safety,
notification-suppression, tenant-isolation, and authorization guarantees —
exercised through the real HTTP endpoint (the full app, every module's
handlers really registered), not bare module functions. Excel gets its
own equivalent pass in Task 16. A failure here means a gap in an earlier
task (1-12), not something to patch around in this file."""

from __future__ import annotations

import asyncio
from uuid import uuid4

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership, User
from app.core.auth.service import create_access_token, hash_password
from app.core.email.encryption import encrypt_password
from app.database import async_session_maker
from app.modules.integrations.models import WebhookDelivery, WebhookSubscription
from app.modules.notifications.models import ClinicNotificationSettings, CommunicationMessage
from app.modules.patients.csv_import import import_patients
from app.modules.patients.models import Patient, PatientImportLog
from app.modules.patients.schemas import PatientCreate
from app.modules.patients.service import DuplicatePatientError, PatientService

# Every notification type's auto_send flipped True, deliberately — suppression
# (Task 3) must override this, not depend on nothing being configured to fire
# in the first place. Three of these (budget_sent, welcome, invoice_sent)
# default to False (see ClinicNotificationSettings.settings) — flipped here on
# purpose, matching the plan's "every type, deliberately" requirement.
_ALL_AUTO_SEND_TRUE = {
    "appointment_confirmation": {"auto_send": True, "enabled": True},
    "appointment_cancelled": {"auto_send": True, "enabled": True},
    "appointment_reminder": {"auto_send": True, "enabled": True, "hours_before": 24},
    "appointment_reschedule": {"auto_send": True, "enabled": True},
    "budget_sent": {"auto_send": True, "enabled": True},
    "budget_accepted": {"auto_send": True, "enabled": True},
    "welcome": {"auto_send": True, "enabled": True},
    "invoice_sent": {"auto_send": True, "enabled": True},
    "budget_reminder": {"auto_send": True, "enabled": True},
    "recall_reminder": {"auto_send": True, "enabled": True},
    "prescription_issued": {"auto_send": True, "enabled": True},
    "payment_recorded": {"auto_send": True, "enabled": True},
    "credit_note_issued": {"auto_send": True, "enabled": True},
    "treatment_completed": {"auto_send": True, "enabled": True},
}


async def test_1000_row_import_sends_zero_external_communications(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic, db_session: AsyncSession
) -> None:
    """An active webhook subscription on patient.created, stacked with every
    notification type's auto_send=True, proves suppression is actually
    happening — not just that nothing was configured to fire."""
    db_session.add(
        WebhookSubscription(
            clinic_id=test_clinic.id,
            target_url="https://example.com/hook",
            event_types=["patient.created"],
            secret_encrypted=encrypt_password("whsec"),
        )
    )
    db_session.add(
        ClinicNotificationSettings(clinic_id=test_clinic.id, settings=_ALL_AUTO_SEND_TRUE)
    )
    await db_session.commit()

    content = "first_name,last_name,phone\n" + "\n".join(
        f"P{i},Test,70{i:06d}" for i in range(1000)
    ) + "\n"
    response = await client.post(
        "/api/v1/patients/import.csv?dry_run=false",
        files={"file": ("patients.csv", content.encode(), "text/csv")},
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    report = response.json()["data"]
    assert report["created"] == 1000

    assert (await db_session.execute(select(CommunicationMessage))).scalars().all() == []
    assert (await db_session.execute(select(WebhookDelivery))).scalars().all() == []

    patients = (
        (await db_session.execute(select(Patient).where(Patient.clinic_id == test_clinic.id)))
        .scalars()
        .all()
    )
    assert len(patients) == 1000  # internal processing still happened

    log = (
        await db_session.execute(
            select(PatientImportLog).where(PatientImportLog.clinic_id == test_clinic.id)
        )
    ).scalar_one()
    assert log.created_count == 1000


async def test_import_never_reports_another_clinics_patient_as_a_duplicate(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic, db_session: AsyncSession
) -> None:
    """Tenant isolation: an identical identity sitting in a different
    clinic must never surface as a duplicate in this clinic's preview."""
    other_clinic = Clinic(
        id=uuid4(), name="Other Clinic", tax_id=f"B{uuid4().int % 10**8:08d}", address={}
    )
    db_session.add(other_clinic)
    await db_session.flush()
    db_session.add(
        Patient(
            clinic_id=other_clinic.id,
            first_name="Ana",
            last_name="Garcia",
            phone="+34600111222",
        )
    )
    await db_session.commit()

    content = "first_name,last_name,phone\nAna,Garcia,+34600111222\n"
    response = await client.post(
        "/api/v1/patients/import.csv",  # dry_run defaults True — exercises the preview
        files={"file": ("patients.csv", content.encode(), "text/csv")},
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    report = response.json()["data"]
    assert report["valid"] == 1
    assert report["duplicates"] == []


async def test_import_requires_patients_write_permission(
    client: AsyncClient, db_session: AsyncSession, test_clinic: Clinic
) -> None:
    """``hygienist`` only has ``patients.read`` — import must not open a
    side door around that."""
    hygienist = User(
        email=f"hyg-{uuid4().hex[:8]}@test.clinic",
        password_hash=hash_password("TestPass1234"),
        first_name="Hyg",
        last_name="Staff",
    )
    db_session.add(hygienist)
    await db_session.flush()
    db_session.add(
        ClinicMembership(user_id=hygienist.id, clinic_id=test_clinic.id, role="hygienist")
    )
    await db_session.commit()
    headers = {
        "Authorization": f"Bearer {create_access_token(hygienist.id, token_version=hygienist.token_version)}"
    }

    content = "first_name,last_name,phone\nAna,Garcia,+34600111222\n"
    response = await client.post(
        "/api/v1/patients/import.csv",
        files={"file": ("patients.csv", content.encode(), "text/csv")},
        headers=headers,
    )
    assert response.status_code == 403, response.text


async def test_duplicate_override_is_actually_persisted_in_the_activity_journal_with_the_real_actor(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic, test_patient: Patient
) -> None:
    """End-to-end proof of the "audited" requirement: this runs through the
    real app, so activity_journal's own event-bus subscription is really
    registered (unlike the unit test in Task 2, which only proves the
    payload shape) — a row must actually land in its table."""
    me = await client.get("/api/v1/auth/me", headers=auth_headers)
    user_id = me.json()["data"]["user"]["id"]

    response = await client.post(
        "/api/v1/patients?allow_duplicate=true",
        json={
            "first_name": test_patient.first_name,
            "last_name": test_patient.last_name,
            "phone": test_patient.phone,
        },
        headers=auth_headers,
    )
    assert response.status_code == 201, response.text
    new_patient_id = response.json()["data"]["id"]

    journal_response = await client.get(
        f"/api/v1/activity_journal/?event_type=patient.created&patient_id={new_patient_id}",
        headers=auth_headers,
    )
    assert journal_response.status_code == 200, journal_response.text
    entries = journal_response.json()["data"]
    assert len(entries) == 1
    assert entries[0]["actor_id"] == user_id
    assert entries[0]["payload"]["duplicate_override_of"] == str(test_patient.id)


async def test_manual_and_csv_creation_race_on_the_same_identity() -> None:
    """Cross-path concurrency, not just CSV-vs-CSV: a manual create and a
    one-row CSV commit for the same identity, run concurrently via real
    independent connections (same pattern as Task 2's own concurrency
    test) — exactly one must succeed."""
    async with async_session_maker() as db:
        clinic = Clinic(
            id=uuid4(),
            name="Cross-Path Race Clinic",
            tax_id=f"B{uuid4().int % 10**8:08d}",
            address={},
        )
        db.add(clinic)
        await db.commit()
        clinic_id = clinic.id

    identity = {"first_name": "Ana", "last_name": "Garcia", "phone": "+34600111222"}

    async def _manual_create():
        async with async_session_maker() as db:
            try:
                p = await PatientService.create_patient(
                    db, clinic_id, dict(identity), created_by_user_id=uuid4()
                )
                await db.commit()
                return ("created", p.id)
            except DuplicatePatientError:
                return ("duplicate", None)

    async def _csv_commit():
        async with async_session_maker() as db:
            created, skipped = await import_patients(
                db,
                clinic_id,
                [PatientCreate(**identity)],
                allow_duplicates=False,
                created_by_user_id=uuid4(),
            )
            await db.commit()
            return ("created", created[0].id) if created else ("duplicate", None)

    results = await asyncio.gather(_manual_create(), _csv_commit())
    outcomes = [r[0] for r in results]
    assert outcomes.count("created") == 1
    assert outcomes.count("duplicate") == 1
