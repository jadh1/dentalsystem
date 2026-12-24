"""GitHub #59/staff-push-infra: the persistent staff alert inbox.

``GET /my-alerts`` / ``POST /my-alerts/{id}/read`` read and mutate the
same ``CommunicationMessage`` row every channel uses — these tests pin
ownership scoping (never another staff member's or clinic's alert) and
the unread-count bookkeeping, using ``NotificationGateway.enqueue``
directly to create rows the same way a real handler would.
"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership, User
from app.core.auth.service import hash_password
from app.modules.notifications.gateway import NotificationGateway


async def _me_id(client: AsyncClient, auth_headers: dict) -> UUID:
    me = await client.get("/api/v1/auth/me", headers=auth_headers)
    return UUID(me.json()["data"]["user"]["id"])


async def _other_staff(db: AsyncSession, clinic: Clinic) -> User:
    user = User(
        id=uuid4(),
        email=f"o-{uuid4().hex[:6]}@t.c",
        password_hash=hash_password("TestPass1234"),
        first_name="Other",
        last_name="Staff",
        is_active=True,
    )
    db.add(user)
    await db.flush()
    db.add(ClinicMembership(id=uuid4(), user_id=user.id, clinic_id=clinic.id, role="receptionist"))
    await db.commit()
    return user


@pytest.mark.asyncio
async def test_empty_inbox(client: AsyncClient, auth_headers: dict, test_clinic: Clinic) -> None:
    r = await client.get("/api/v1/notifications/my-alerts", headers=auth_headers)
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["items"] == []
    assert data["unread_count"] == 0
    assert data["has_more"] is False


@pytest.mark.asyncio
async def test_alert_appears_and_unread_count_tracks_it(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic, db_session: AsyncSession
) -> None:
    me = await _me_id(client, auth_headers)
    await NotificationGateway.enqueue(
        db=db_session,
        clinic_id=test_clinic.id,
        notification_type="appointment_checked_in",
        context={"destination_path": "/appointments?highlight=abc"},
        recipient_user_id=me,
        channels=["push"],
        subject="Patient arrived",
        body_text="Ahmad Hassan has arrived for the 10:30 AM appointment at Main Clinic.",
        force_send=True,
        triggered_by_event="appointment.checked_in",
        dedup_key=f"appointment_checked_in:{uuid4()}:{me}",
    )
    await db_session.commit()

    r = await client.get("/api/v1/notifications/my-alerts", headers=auth_headers)
    assert r.status_code == 200
    data = r.json()["data"]
    assert len(data["items"]) == 1
    item = data["items"][0]
    assert item["notification_type"] == "appointment_checked_in"
    assert item["subject"] == "Patient arrived"
    assert "Ahmad Hassan" in item["body_text"]
    assert item["destination_path"] == "/appointments?highlight=abc"
    assert item["read_at"] is None
    assert data["unread_count"] == 1

    # Mark it read.
    read = await client.post(
        f"/api/v1/notifications/my-alerts/{item['id']}/read", headers=auth_headers
    )
    assert read.status_code == 200
    assert read.json()["data"]["read_at"] is not None

    r2 = await client.get("/api/v1/notifications/my-alerts", headers=auth_headers)
    assert r2.json()["data"]["unread_count"] == 0
    assert r2.json()["data"]["items"][0]["read_at"] is not None


@pytest.mark.asyncio
async def test_never_sees_another_staff_members_alert(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic, db_session: AsyncSession
) -> None:
    other = await _other_staff(db_session, test_clinic)
    await NotificationGateway.enqueue(
        db=db_session,
        clinic_id=test_clinic.id,
        notification_type="appointment_checked_in",
        context={},
        recipient_user_id=other.id,
        channels=["push"],
        subject="Patient arrived",
        body_text="Someone else's patient arrived.",
        force_send=True,
        triggered_by_event="appointment.checked_in",
        dedup_key=f"appointment_checked_in:{uuid4()}:{other.id}",
    )
    await db_session.commit()

    r = await client.get("/api/v1/notifications/my-alerts", headers=auth_headers)
    assert r.json()["data"]["items"] == []
    assert r.json()["data"]["unread_count"] == 0


@pytest.mark.asyncio
async def test_cannot_mark_another_staff_members_alert_read(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic, db_session: AsyncSession
) -> None:
    other = await _other_staff(db_session, test_clinic)
    msg = await NotificationGateway.enqueue(
        db=db_session,
        clinic_id=test_clinic.id,
        notification_type="appointment_checked_in",
        context={},
        recipient_user_id=other.id,
        channels=["push"],
        subject="Patient arrived",
        body_text="Someone else's patient arrived.",
        force_send=True,
        triggered_by_event="appointment.checked_in",
        dedup_key=f"appointment_checked_in:{uuid4()}:{other.id}",
    )
    await db_session.commit()

    r = await client.post(
        f"/api/v1/notifications/my-alerts/{msg.id}/read", headers=auth_headers
    )
    assert r.status_code == 404

    # Confirm it genuinely stayed unread.
    from app.modules.notifications.models import CommunicationMessage

    row = (
        await db_session.execute(
            select(CommunicationMessage).where(CommunicationMessage.id == msg.id)
        )
    ).scalar_one()
    assert row.read_at is None


@pytest.mark.asyncio
async def test_never_sees_an_alert_from_another_clinic(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic, db_session: AsyncSession
) -> None:
    me = await _me_id(client, auth_headers)
    other_clinic = Clinic(id=uuid4(), name="Other Clinic", tax_id="B00000003")
    db_session.add(other_clinic)
    await db_session.flush()
    # Same user id, but the alert belongs to a DIFFERENT clinic (e.g. the
    # id collided with a staff member of another clinic entirely in a
    # contrived scenario) — the clinic filter must still exclude it.
    await NotificationGateway.enqueue(
        db=db_session,
        clinic_id=other_clinic.id,
        notification_type="appointment_checked_in",
        context={},
        recipient_user_id=me,
        channels=["push"],
        subject="Patient arrived",
        body_text="Arrived at the other clinic.",
        force_send=True,
        triggered_by_event="appointment.checked_in",
        dedup_key=f"appointment_checked_in:{uuid4()}:{me}",
    )
    await db_session.commit()

    r = await client.get("/api/v1/notifications/my-alerts", headers=auth_headers)
    assert r.json()["data"]["items"] == []
