"""Per-clinic email daily rate limit (SUB-C Task 6), generalizing the
existing SMS cost guard with an inverted disabled sentinel: email
defaults to unlimited (``email_daily_limit=0``), unlike SMS's default
cap of 100 where ``0`` means an explicit admin lockout.
"""

from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.notifications.channels import (
    AdapterResult,
    Channel,
    SendStatus,
    channel_registry,
)
from app.modules.notifications.gateway import NotificationGateway
from app.modules.notifications.service import NotificationService


@pytest_asyncio.fixture
async def sms_adapter():
    """A fake SMS adapter that always sends, registered for the test.

    SMS (unlike WhatsApp) needs no approved Meta template to resolve —
    text-only, so it's the simplest real fallback target to prove
    exhaustion doesn't dead-end.
    """

    class FakeSms:
        channel = Channel.SMS
        adapter_name = "fake_sms_test_email_limit"

        async def supports(self, db, clinic_id):  # noqa: ARG002
            return True

        async def send(self, db, msg):  # noqa: ARG002
            return AdapterResult(
                status=SendStatus.SENT, provider="fake_sms", provider_message_id="sms.x"
            )

    adapter = FakeSms()
    channel_registry.register(adapter)
    yield adapter
    channel_registry.unregister("fake_sms_test_email_limit")


async def _channel_settings(db: AsyncSession, clinic_id, preferred: str = "email"):
    settings = await NotificationService.get_or_create_clinic_settings(db, clinic_id)
    settings.preferred_channel = preferred
    settings.fallback_enabled = True
    settings.manual_channels = [preferred, "sms"]
    await db.commit()
    return settings


@pytest.mark.asyncio
async def test_email_within_default_limit_is_not_blocked(db_session: AsyncSession, test_patient):
    """Default email_daily_limit (0) never blocks — email has always
    been uncapped and must stay that way unless an admin opts in."""
    clinic_id = test_patient.clinic_id
    assert await NotificationGateway._email_within_limit(db_session, clinic_id) is True


@pytest.mark.asyncio
async def test_email_blocked_once_daily_cap_reached(db_session: AsyncSession, test_patient):
    """Second email of a 1/day clinic is skipped, not queued."""
    clinic_id = test_patient.clinic_id
    patient_id = test_patient.id
    settings = await NotificationService.get_or_create_clinic_settings(db_session, clinic_id)
    settings.email_daily_limit = 1
    await db_session.commit()

    first = await NotificationGateway.enqueue(
        db_session,
        clinic_id,
        "appointment_confirmation",
        context={},
        patient_id=patient_id,
        channels=["email"],
    )
    assert first.status == "queued"

    second = await NotificationGateway.enqueue(
        db_session,
        clinic_id,
        "appointment_reminder",
        context={},
        patient_id=patient_id,
        channels=["email"],
    )
    assert second.status == "skipped"
    assert second.error_message == "email_rate_limited"


@pytest.mark.asyncio
async def test_email_rate_limit_ignores_simulated_sends(db_session: AsyncSession, test_patient):
    """Same A6-closure reasoning as the SMS cap: a 'simulated' send
    never reached a real provider and cost nothing, so it must not
    consume the cap."""
    from app.modules.notifications.models import CommunicationMessage

    clinic_id = test_patient.clinic_id
    settings = await NotificationService.get_or_create_clinic_settings(db_session, clinic_id)
    settings.email_daily_limit = 1
    db_session.add(
        CommunicationMessage(
            clinic_id=clinic_id,
            channel="email",
            direction="outbound",
            to_address="patient@test.com",
            template_key="appointment_confirmation",
            message_kind="session",
            status="simulated",
        )
    )
    await db_session.commit()

    assert await NotificationGateway._email_within_limit(db_session, clinic_id) is True


@pytest.mark.asyncio
async def test_email_rate_limit_falls_back_to_next_channel(
    db_session: AsyncSession, test_patient, sms_adapter
):
    """An exhausted email cap is not a dead end: fallback still reaches
    SMS when it's configured as the clinic's next channel."""
    clinic_id = test_patient.clinic_id
    patient_id = test_patient.id
    settings = await _channel_settings(db_session, clinic_id, preferred="email")
    settings.email_daily_limit = 1
    await db_session.commit()

    # Exhaust the cap with one email first.
    first = await NotificationGateway.enqueue(
        db_session,
        clinic_id,
        "appointment_confirmation",
        context={},
        patient_id=patient_id,
        channels=["email", "sms"],
    )
    assert first.status == "queued"
    assert first.channel == "email"

    second = await NotificationGateway.enqueue(
        db_session,
        clinic_id,
        "appointment_reminder",
        context={},
        patient_id=patient_id,
        channels=["email", "sms"],
    )
    assert second.status == "queued"
    assert second.channel == "sms"


@pytest.mark.asyncio
async def test_password_reset_is_never_subject_to_the_email_rate_limit(
    client: AsyncClient, db_session: AsyncSession, test_patient
):
    """Password reset bypasses the gateway entirely (no clinic_id on its
    send path) — an exhausted per-clinic cap must never block it."""
    from app.core.auth.models import User
    from app.core.auth.service import hash_password

    clinic_id = test_patient.clinic_id
    settings = await NotificationService.get_or_create_clinic_settings(db_session, clinic_id)
    settings.email_daily_limit = 1
    await db_session.commit()

    # Exhaust the cap.
    await NotificationGateway.enqueue(
        db_session,
        clinic_id,
        "appointment_confirmation",
        context={},
        patient_id=test_patient.id,
        channels=["email"],
    )

    user = User(
        email="rate-limit-reset@example.com",
        password_hash=hash_password("OldPassword123"),
        first_name="Rate",
        last_name="Limit",
        is_active=True,
    )
    db_session.add(user)
    await db_session.commit()

    with patch(
        "app.core.email.service.email_service.send_templated",
        new=AsyncMock(return_value=None),
    ) as mocked_send:
        response = await client.post(
            "/api/v1/auth/forgot-password", json={"email": "rate-limit-reset@example.com"}
        )
    assert response.status_code == 202
    mocked_send.assert_called_once()


@pytest.mark.asyncio
async def test_settings_put_email_daily_limit_round_trips(client, auth_headers, test_clinic):
    """The persisted cap is echoed back, not the schema default."""
    response = await client.put(
        "/api/v1/notifications/settings",
        json={"email_daily_limit": 50},
        headers=auth_headers,
    )
    assert response.status_code == 200
    assert response.json()["data"]["email_daily_limit"] == 50

    response = await client.get("/api/v1/notifications/settings", headers=auth_headers)
    assert response.json()["data"]["email_daily_limit"] == 50
