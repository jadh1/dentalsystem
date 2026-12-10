"""EmailWebhookEvent / EmailSuppression models (SUB-A task 2).

EmailWebhookEvent: durable, idempotent log of every Resend webhook event
received, unique on (provider, event_id). ``applied``/``pending_reason``
split "recorded" from "successfully applied" (SUB-A task 2's durability
correction) — Task 3 sets these when handling a webhook; Task 5's
reconciliation sweep retries unapplied rows.

EmailSuppression: provider-scoped suppression list, unique on
(provider, email_address), email_address always normalized (lower-cased)
via ``normalize_email_address`` before every write and lookup.
"""

from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError

from app.modules.notifications.models import EmailSuppression, EmailWebhookEvent
from app.modules.notifications.webhook_support import normalize_email_address


@pytest.mark.asyncio
async def test_webhook_event_unique_per_provider_and_event_id(db_session):
    first = EmailWebhookEvent(
        provider="resend",
        event_id="msg_abc",
        event_type="email.delivered",
        raw_payload={},
    )
    db_session.add(first)
    await db_session.commit()

    dup = EmailWebhookEvent(
        provider="resend",
        event_id="msg_abc",
        event_type="email.delivered",
        raw_payload={},
    )
    db_session.add(dup)
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


@pytest.mark.asyncio
async def test_same_event_id_allowed_across_different_providers(db_session):
    first = EmailWebhookEvent(
        provider="resend", event_id="shared-id", event_type="email.delivered", raw_payload={}
    )
    second = EmailWebhookEvent(
        provider="other_provider",
        event_id="shared-id",
        event_type="email.delivered",
        raw_payload={},
    )
    db_session.add_all([first, second])
    await db_session.commit()  # must not raise


@pytest.mark.asyncio
async def test_webhook_event_starts_unapplied_with_no_reason(db_session):
    event = EmailWebhookEvent(
        provider="resend",
        event_id=f"evt-{uuid4()}",
        event_type="email.sent",
        raw_payload={"type": "email.sent"},
    )
    db_session.add(event)
    await db_session.commit()

    assert event.applied is False
    assert event.pending_reason is None
    assert event.applied_at is None


@pytest.mark.asyncio
async def test_suppression_allows_null_clinic_id_for_platform_wide(db_session):
    row = EmailSuppression(
        clinic_id=None,
        provider="resend",
        email_address="bounced@example.com",
        reason="bounce",
    )
    db_session.add(row)
    await db_session.commit()  # must not raise
    assert row.clinic_id is None


@pytest.mark.asyncio
async def test_suppression_unique_per_provider_and_email_address(db_session):
    first = EmailSuppression(
        clinic_id=None, provider="resend", email_address="dup@example.com", reason="bounce"
    )
    db_session.add(first)
    await db_session.commit()

    dup = EmailSuppression(
        clinic_id=None, provider="resend", email_address="dup@example.com", reason="complaint"
    )
    db_session.add(dup)
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


def test_normalize_email_address_lowercases_and_strips():
    assert normalize_email_address("  Bounced@Example.COM  ") == "bounced@example.com"


def test_normalize_email_address_idempotent():
    normalized = normalize_email_address("already@lower.case")
    assert normalize_email_address(normalized) == normalized
