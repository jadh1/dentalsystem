"""Debounced admin alert on repeated email delivery failure (SUB-C Task 3).

NOTIFICATION_FAILED is published by NotificationGateway._mark_failed on
every failed send, for every channel, with zero subscribers before this
change. This handler is its first: alerts a clinic's admins when the
*email* channel specifically fails, throttled to one alert per
FAILURE_ALERT_THROTTLE (30 min) — mirroring verifactu_settings'
last_rejected_alert_at pattern exactly, so a systemic outage doesn't
page an admin once per failed message.

``test_clinic`` (tests/conftest.py) already assigns its auth-fixture
user as the clinic's one admin — no separate admin fixture is needed
or correct to add on top of it.
"""

from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic
from app.core.email.providers.base import EmailResult, EmailStatus
from app.modules.notifications.handlers import NotificationHandlers
from app.modules.notifications.service import NotificationService


def _failure_payload(clinic_id, *, channel: str = "email", is_test_send: bool = False) -> dict:
    return {
        "clinic_id": str(clinic_id),
        "patient_id": None,
        "message_id": str(uuid4()),
        "channel": channel,
        "template_key": "welcome",
        "subject": "x",
        "status": "failed",
        "error_message": "SMTP timeout",
        "occurred_at": None,
        "is_test_send": is_test_send,
    }


@pytest.mark.asyncio
async def test_two_failures_within_throttle_window_send_one_alert(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch
) -> None:
    """test_clinic has exactly one admin. The first failure alerts it;
    a second failure inside the throttle window must not alert again."""
    await NotificationService.get_or_create_clinic_settings(db_session, test_clinic.id)
    await db_session.commit()

    sent = []

    async def fake_send_templated(**kwargs):
        sent.append(kwargs)
        return EmailResult(status=EmailStatus.SUCCESS, provider="fake")

    monkeypatch.setattr("app.core.email.service.email_service.send_templated", fake_send_templated)

    payload = _failure_payload(test_clinic.id)
    await NotificationHandlers.on_notification_failed(payload)
    await NotificationHandlers.on_notification_failed(payload)

    assert len(sent) == 1
    assert sent[0]["template_key"] == "email_delivery_failure_alert"
    assert sent[0]["to_email"] == "test@example.com"


@pytest.mark.asyncio
async def test_test_send_failure_never_alerts_or_consumes_the_throttle(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch
) -> None:
    """GitHub #95 (DF-94): a failed template test-send must never be
    mistaken for an operational failure — it must not alert, and (the
    real-world consequence) must not silence the alert for the next
    GENUINE production failure that follows it."""
    await NotificationService.get_or_create_clinic_settings(db_session, test_clinic.id)
    await db_session.commit()

    sent = []

    async def fake_send_templated(**kwargs):
        sent.append(kwargs)
        return EmailResult(status=EmailStatus.SUCCESS, provider="fake")

    monkeypatch.setattr("app.core.email.service.email_service.send_templated", fake_send_templated)

    test_failure = _failure_payload(test_clinic.id, is_test_send=True)
    await NotificationHandlers.on_notification_failed(test_failure)
    assert sent == []  # the test failure alerted nobody...

    real_failure = _failure_payload(test_clinic.id, is_test_send=False)
    await NotificationHandlers.on_notification_failed(real_failure)
    assert len(sent) == 1  # ...and never silenced the real failure right after it


@pytest.mark.asyncio
async def test_failed_alert_delivery_does_not_consume_the_throttle(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch
) -> None:
    """GitHub #95 (DF-94): if the alert itself fails to send (plausible
    exactly when this fires — the deployment's own email path is what's
    broken), the throttle must not advance as if an admin were actually
    notified. The next failure must get a real retry, not a silent skip."""
    await NotificationService.get_or_create_clinic_settings(db_session, test_clinic.id)
    await db_session.commit()

    sent = []
    outcomes = iter([EmailStatus.FAILED, EmailStatus.SUCCESS])

    async def fake_send_templated(**kwargs):
        sent.append(kwargs)
        return EmailResult(status=next(outcomes), provider="fake")

    monkeypatch.setattr("app.core.email.service.email_service.send_templated", fake_send_templated)

    payload = _failure_payload(test_clinic.id)
    await NotificationHandlers.on_notification_failed(payload)  # the alert itself fails
    await NotificationHandlers.on_notification_failed(payload)  # must still retry, not skip

    assert len(sent) == 2


@pytest.mark.asyncio
async def test_non_email_failure_is_ignored(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch
) -> None:
    await NotificationService.get_or_create_clinic_settings(db_session, test_clinic.id)
    await db_session.commit()

    sent = []

    async def fake_send_templated(**kwargs):
        sent.append(kwargs)

    monkeypatch.setattr("app.core.email.service.email_service.send_templated", fake_send_templated)

    payload = _failure_payload(test_clinic.id, channel="sms")
    await NotificationHandlers.on_notification_failed(payload)

    assert sent == []


@pytest.mark.asyncio
async def test_no_settings_row_sends_nothing_rather_than_unthrottled(
    db_session: AsyncSession, monkeypatch
) -> None:
    """A clinic with no ClinicNotificationSettings row (bug A5 should
    prevent this in practice) has no throttle counter to update —
    sending anyway would be unbounded, exactly what this handler exists
    to prevent. Uses a bare Clinic, deliberately bypassing test_clinic
    (which always provisions settings) to construct this edge case."""
    clinic = Clinic(id=uuid4(), name="No Settings Clinic", tax_id="B99999999")
    db_session.add(clinic)
    await db_session.commit()

    sent = []

    async def fake_send_templated(**kwargs):
        sent.append(kwargs)

    monkeypatch.setattr("app.core.email.service.email_service.send_templated", fake_send_templated)

    payload = _failure_payload(clinic.id)
    await NotificationHandlers.on_notification_failed(payload)

    assert sent == []
