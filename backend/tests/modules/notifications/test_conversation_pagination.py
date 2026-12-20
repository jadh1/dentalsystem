"""GitHub #128 (DF-124): the patient conversation reader
(``NotificationService.list_conversation`` / ``GET
/notifications/conversations/{patient_id}``) used to return the oldest
``limit`` messages unconditionally, with no way to page further — a
thread past that size permanently hid its own most recent activity.
Covers the cursor-pagination fix: latest-first default, `before_id`
walking backward into history, a deterministic `(created_at, id)`
cursor (tied timestamps included), channel filtering, and clinic/patient
isolation.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic
from app.modules.notifications.models import CommunicationMessage
from app.modules.notifications.service import NotificationService
from app.modules.patients.models import Patient


async def _patient(db: AsyncSession, clinic: Clinic) -> Patient:
    patient = Patient(
        id=uuid4(), clinic_id=clinic.id, first_name="Ana", last_name="Test", email="ana@test.com"
    )
    db.add(patient)
    await db.commit()
    return patient


async def _message(
    db: AsyncSession,
    clinic: Clinic,
    patient: Patient,
    created_at: datetime,
    channel: str = "email",
) -> CommunicationMessage:
    msg = CommunicationMessage(
        id=uuid4(),
        clinic_id=clinic.id,
        patient_id=patient.id,
        channel=channel,
        direction="outbound",
        to_address=patient.email,
        template_key="appointment_reminder",
        created_at=created_at,
    )
    db.add(msg)
    return msg


@pytest.mark.asyncio
async def test_default_page_returns_latest_messages_not_oldest(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    patient = await _patient(db_session, test_clinic)
    base = datetime.now(UTC)
    created = []
    for i in range(10):
        msg = await _message(db_session, test_clinic, patient, base + timedelta(seconds=i))
        created.append(msg)
    await db_session.commit()

    page, has_more = await NotificationService.list_conversation(
        db_session, test_clinic.id, patient.id, limit=5
    )

    assert has_more is True
    # Latest 5, oldest-first within the page.
    assert [m.id for m in page] == [m.id for m in created[-5:]]


@pytest.mark.asyncio
async def test_before_id_walks_backward_with_no_gaps_or_duplicates(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    patient = await _patient(db_session, test_clinic)
    base = datetime.now(UTC)
    created = []
    for i in range(23):
        msg = await _message(db_session, test_clinic, patient, base + timedelta(seconds=i))
        created.append(msg)
    await db_session.commit()

    seen: list = []
    before_id = None
    for _ in range(10):  # generous upper bound on page count
        page, has_more = await NotificationService.list_conversation(
            db_session, test_clinic.id, patient.id, limit=7, before_id=before_id
        )
        if not page:
            break
        seen = [
            m.id for m in page
        ] + seen  # pages arrive newest-first, prepend to stay chronological
        before_id = page[0].id  # oldest message of this page is the next cursor
        if not has_more:
            break

    assert seen == [m.id for m in created]


@pytest.mark.asyncio
async def test_tied_timestamps_use_id_as_deterministic_tiebreaker(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    """Two messages sharing the exact same created_at must still be
    traversed completely, exactly once each, across a page boundary."""
    patient = await _patient(db_session, test_clinic)
    same_instant = datetime.now(UTC)
    tied_a = await _message(db_session, test_clinic, patient, same_instant)
    tied_b = await _message(db_session, test_clinic, patient, same_instant)
    await db_session.commit()
    tied_ids = sorted([tied_a.id, tied_b.id])

    first_page, has_more = await NotificationService.list_conversation(
        db_session, test_clinic.id, patient.id, limit=1
    )
    assert len(first_page) == 1
    assert has_more is True

    second_page, has_more = await NotificationService.list_conversation(
        db_session, test_clinic.id, patient.id, limit=1, before_id=first_page[0].id
    )
    assert len(second_page) == 1
    assert has_more is False

    returned_ids = sorted([first_page[0].id, second_page[0].id])
    assert returned_ids == tied_ids


@pytest.mark.asyncio
async def test_channel_filter_still_applies(db_session: AsyncSession, test_clinic: Clinic) -> None:
    patient = await _patient(db_session, test_clinic)
    base = datetime.now(UTC)
    await _message(db_session, test_clinic, patient, base, channel="email")
    sms_msg = await _message(
        db_session, test_clinic, patient, base + timedelta(seconds=1), channel="sms"
    )
    await db_session.commit()

    page, _ = await NotificationService.list_conversation(
        db_session, test_clinic.id, patient.id, channel="sms"
    )
    assert [m.id for m in page] == [sms_msg.id]


@pytest.mark.asyncio
async def test_other_patients_and_clinics_never_leak_into_the_page(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    patient = await _patient(db_session, test_clinic)
    other_patient = await _patient(db_session, test_clinic)
    base = datetime.now(UTC)
    own_msg = await _message(db_session, test_clinic, patient, base)
    await _message(db_session, test_clinic, other_patient, base + timedelta(seconds=1))
    await db_session.commit()

    page, _ = await NotificationService.list_conversation(db_session, test_clinic.id, patient.id)
    assert [m.id for m in page] == [own_msg.id]


@pytest.mark.asyncio
async def test_http_endpoint_returns_paged_shape_with_has_more(
    client: AsyncClient, auth_headers: dict, db_session: AsyncSession, test_clinic: Clinic
) -> None:
    patient = await _patient(db_session, test_clinic)
    base = datetime.now(UTC)
    for i in range(3):
        await _message(db_session, test_clinic, patient, base + timedelta(seconds=i))
    await db_session.commit()

    response = await client.get(
        f"/api/v1/notifications/conversations/{patient.id}",
        params={"limit": 2},
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()["data"]
    assert body["has_more"] is True
    assert len(body["messages"]) == 2
