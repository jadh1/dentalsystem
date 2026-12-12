"""Webhook reconciliation sweep (SUB-A task 5): retries EmailWebhookEvent
rows that arrived before their referenced CommunicationMessage existed
(the early-arrival race), and gives up on rows stuck past the window."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.modules.notifications.models import CommunicationMessage, EmailWebhookEvent
from app.modules.notifications.webhook_reconciliation import reconcile_pending_webhook_events


async def _unapplied_event(db, event_id: str, email_id: str, received_at=None) -> EmailWebhookEvent:
    event = EmailWebhookEvent(
        provider="resend",
        event_id=event_id,
        event_type="email.delivered",
        raw_payload={"type": "email.delivered", "data": {"email_id": email_id}},
        applied=False,
        pending_reason="communication_message_not_found",
    )
    db.add(event)
    await db.commit()
    if received_at is not None:
        event.received_at = received_at
        await db.commit()
    return event


@pytest.mark.asyncio
async def test_pending_event_is_applied_once_message_exists(db_session, test_patient):
    event = await _unapplied_event(db_session, "evt_1", "re_pending_1")
    msg = CommunicationMessage(
        clinic_id=test_patient.clinic_id,
        channel="email",
        to_address="patient@example.com",
        patient_id=test_patient.id,
        template_key="appointment_reminder",
        status="sent",
        provider="resend",
        provider_message_id="re_pending_1",
    )
    db_session.add(msg)
    await db_session.commit()

    result = await reconcile_pending_webhook_events(db_session)
    assert result["applied"] == 1

    await db_session.refresh(event)
    assert event.applied is True
    assert event.applied_at is not None
    await db_session.refresh(msg)
    assert msg.status == "delivered"


@pytest.mark.asyncio
async def test_still_missing_message_within_window_stays_pending(db_session):
    event = await _unapplied_event(db_session, "evt_2", "re_still_missing")

    result = await reconcile_pending_webhook_events(db_session, give_up_after_minutes=60)
    assert result["still_pending"] == 1
    assert result["given_up"] == 0

    await db_session.refresh(event)
    assert event.applied is False
    assert event.pending_reason == "communication_message_not_found"


@pytest.mark.asyncio
async def test_gives_up_after_window_and_flags_for_manual_review(db_session):
    old = datetime.now(UTC) - timedelta(minutes=120)
    event = await _unapplied_event(db_session, "evt_3", "re_gave_up", received_at=old)

    result = await reconcile_pending_webhook_events(db_session, give_up_after_minutes=60)
    assert result["given_up"] == 1
    assert result["applied"] == 0

    await db_session.refresh(event)
    assert event.applied is False
    assert event.pending_reason == "give_up_communication_message_never_found"


@pytest.mark.asyncio
async def test_already_applied_rows_are_never_reprocessed(db_session, test_patient):
    msg = CommunicationMessage(
        clinic_id=test_patient.clinic_id,
        channel="email",
        to_address="patient@example.com",
        patient_id=test_patient.id,
        template_key="appointment_reminder",
        status="delivered",
        provider="resend",
        provider_message_id="re_already_applied",
        delivered_at=datetime.now(UTC),
    )
    db_session.add(msg)
    event = EmailWebhookEvent(
        provider="resend",
        event_id="evt_4",
        event_type="email.delivered",
        raw_payload={},
        applied=True,
        applied_at=datetime.now(UTC),
    )
    db_session.add(event)
    await db_session.commit()
    original_applied_at = event.applied_at

    result = await reconcile_pending_webhook_events(db_session)
    assert result["applied"] == 0
    assert result["still_pending"] == 0
    assert result["given_up"] == 0

    await db_session.refresh(event)
    assert event.applied_at == original_applied_at


@pytest.mark.asyncio
async def test_already_given_up_rows_are_never_reprocessed(db_session):
    old = datetime.now(UTC) - timedelta(minutes=120)
    event = await _unapplied_event(db_session, "evt_5", "re_already_given_up", received_at=old)
    event.pending_reason = "give_up_communication_message_never_found"
    await db_session.commit()

    result = await reconcile_pending_webhook_events(db_session, give_up_after_minutes=60)
    assert result == {"applied": 0, "still_pending": 0, "given_up": 0}

    # verify the row is still findable and unchanged, not silently retried forever
    row = (
        await db_session.execute(
            select(EmailWebhookEvent).where(EmailWebhookEvent.event_id == "evt_5")
        )
    ).scalar_one()
    assert row.pending_reason == "give_up_communication_message_never_found"
