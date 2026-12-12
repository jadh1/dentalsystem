"""Resend webhook endpoint tests (SUB-A task 3): signature verification,
timestamp freshness, idempotent replay handling, delivery-status
application, suppression-event handling, and the durable pending-apply
path for events arriving before our own send() has persisted
provider_message_id.
"""

import asyncio
import base64
import hashlib
import hmac
import json
import time

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings as app_settings
from app.database import async_session_maker
from app.modules.notifications.models import (
    CommunicationMessage,
    EmailSuppression,
    EmailWebhookEvent,
)

WEBHOOK = "/api/v1/notifications/public/resend-webhook"
_SECRET = "whsec_" + base64.b64encode(b"test-resend-webhook-secret!!").decode()


def _signed_headers(payload: dict, secret: str = _SECRET) -> tuple[bytes, dict]:
    raw = json.dumps(payload).encode()
    svix_id = f"msg_{payload.get('type', 'x')}_{id(payload)}"
    svix_timestamp = str(int(time.time()))
    decoded_key = base64.b64decode(secret.removeprefix("whsec_"))
    signed_content = f"{svix_id}.{svix_timestamp}.{raw.decode()}".encode()
    digest = hmac.new(decoded_key, signed_content, hashlib.sha256).digest()
    signature = f"v1,{base64.b64encode(digest).decode()}"
    headers = {
        "svix-id": svix_id,
        "svix-timestamp": svix_timestamp,
        "svix-signature": signature,
        "Content-Type": "application/json",
    }
    return raw, headers


@pytest.fixture(autouse=True)
def _resend_webhook_secret(monkeypatch):
    from pydantic import SecretStr

    monkeypatch.setattr(app_settings, "RESEND_WEBHOOK_SECRET", SecretStr(_SECRET))


async def _sent_message(
    db: AsyncSession, test_patient, provider_message_id: str
) -> CommunicationMessage:
    msg = CommunicationMessage(
        clinic_id=test_patient.clinic_id,
        channel="email",
        to_address="patient@example.com",
        patient_id=test_patient.id,
        template_key="appointment_reminder",
        status="sent",
        provider="resend",
        provider_message_id=provider_message_id,
    )
    db.add(msg)
    await db.commit()
    return msg


@pytest.mark.asyncio
async def test_valid_signature_accepted(
    client: AsyncClient, db_session: AsyncSession, test_patient
):
    msg = await _sent_message(db_session, test_patient, "re_valid_1")
    raw, headers = _signed_headers({"type": "email.delivered", "data": {"email_id": "re_valid_1"}})
    resp = await client.post(WEBHOOK, content=raw, headers=headers)
    assert resp.status_code == 200

    event = (
        await db_session.execute(
            select(EmailWebhookEvent).where(EmailWebhookEvent.event_id == headers["svix-id"])
        )
    ).scalar_one()
    assert event.applied is True

    await db_session.refresh(msg)
    assert msg.status == "delivered"


@pytest.mark.asyncio
async def test_invalid_signature_rejected(client: AsyncClient, db_session: AsyncSession):
    raw, headers = _signed_headers({"type": "email.sent", "data": {"email_id": "re_bad_sig"}})
    headers["svix-signature"] = "v1,dGFtcGVyZWQ="
    resp = await client.post(WEBHOOK, content=raw, headers=headers)
    assert resp.status_code == 401

    count = (
        (
            await db_session.execute(
                select(EmailWebhookEvent).where(EmailWebhookEvent.event_id == headers["svix-id"])
            )
        )
        .scalars()
        .all()
    )
    assert count == []


@pytest.mark.asyncio
async def test_stale_timestamp_rejected_even_with_valid_signature(client: AsyncClient):
    payload = {"type": "email.sent", "data": {"email_id": "re_stale"}}
    raw = json.dumps(payload).encode()
    svix_id = "msg_stale"
    svix_timestamp = str(int(time.time()) - 600)
    decoded_key = base64.b64decode(_SECRET.removeprefix("whsec_"))
    signed_content = f"{svix_id}.{svix_timestamp}.{raw.decode()}".encode()
    digest = hmac.new(decoded_key, signed_content, hashlib.sha256).digest()
    signature = f"v1,{base64.b64encode(digest).decode()}"
    resp = await client.post(
        WEBHOOK,
        content=raw,
        headers={
            "svix-id": svix_id,
            "svix-timestamp": svix_timestamp,
            "svix-signature": signature,
            "Content-Type": "application/json",
        },
    )
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_replayed_event_id_is_idempotent_noop(
    client: AsyncClient, db_session: AsyncSession, test_patient
):
    await _sent_message(db_session, test_patient, "re_replay_1")
    raw, headers = _signed_headers({"type": "email.delivered", "data": {"email_id": "re_replay_1"}})

    first = await client.post(WEBHOOK, content=raw, headers=headers)
    assert first.status_code == 200
    second = await client.post(WEBHOOK, content=raw, headers=headers)
    assert second.status_code == 200

    rows = (
        (
            await db_session.execute(
                select(EmailWebhookEvent).where(EmailWebhookEvent.event_id == headers["svix-id"])
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 1


async def _insert_webhook_event_or_detect_replay(event_id: str) -> str:
    """Mirrors exactly what the route does on receipt: insert, and treat
    a unique-constraint violation as a replay. Uses its own independent
    session (``async_session_maker``, the project's own real-concurrency
    test precedent — see ``test_organization_scoped_rbac.py``) rather
    than the HTTP ``client`` fixture, which shares one session across a
    whole test (documented #188 limitation) and so cannot exercise a
    genuine two-connection race."""
    from sqlalchemy.exc import IntegrityError

    async with async_session_maker() as db:
        db.add(
            EmailWebhookEvent(
                provider="resend", event_id=event_id, event_type="email.delivered", raw_payload={}
            )
        )
        try:
            await db.commit()
            return "inserted"
        except IntegrityError:
            await db.rollback()
            return "replay"


@pytest.mark.asyncio
async def test_concurrent_identical_delivery_is_idempotent(db_session: AsyncSession):
    """Two genuinely independent connections racing to insert the same
    (provider, event_id) — proves the DB unique constraint, not an
    app-level check, is what makes a concurrent replay a no-op. (The
    full route, exercised sequentially in
    ``test_replayed_event_id_is_idempotent_noop`` above, cannot itself be
    driven with true concurrency through this project's shared-session
    test client — see the helper's own docstring.)"""
    event_id = "re_concurrent_race_1"
    results = await asyncio.gather(
        _insert_webhook_event_or_detect_replay(event_id),
        _insert_webhook_event_or_detect_replay(event_id),
    )
    assert sorted(results) == ["inserted", "replay"], results

    rows = (
        (
            await db_session.execute(
                select(EmailWebhookEvent).where(EmailWebhookEvent.event_id == event_id)
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 1


@pytest.mark.asyncio
async def test_unrecognized_event_type_is_acknowledged_not_crashed(
    client: AsyncClient, db_session: AsyncSession
):
    raw, headers = _signed_headers(
        {
            "type": "email.some_future_event_this_code_has_never_seen",
            "data": {"email_id": "re_future"},
        }
    )
    resp = await client.post(WEBHOOK, content=raw, headers=headers)
    assert resp.status_code == 200

    event = (
        await db_session.execute(
            select(EmailWebhookEvent).where(EmailWebhookEvent.event_id == headers["svix-id"])
        )
    ).scalar_one()
    assert event.event_type == "email.some_future_event_this_code_has_never_seen"


@pytest.mark.asyncio
async def test_bounced_event_creates_suppression_row_and_marks_applied(
    client: AsyncClient, db_session: AsyncSession, test_patient
):
    msg = await _sent_message(db_session, test_patient, "re_bounced_hook_1")
    raw, headers = _signed_headers(
        {
            "type": "email.bounced",
            "data": {"email_id": "re_bounced_hook_1", "to": ["bounced-recipient@example.com"]},
        }
    )
    resp = await client.post(WEBHOOK, content=raw, headers=headers)
    assert resp.status_code == 200

    await db_session.refresh(msg)
    assert msg.status == "bounced"

    event = (
        await db_session.execute(
            select(EmailWebhookEvent).where(EmailWebhookEvent.event_id == headers["svix-id"])
        )
    ).scalar_one()
    assert event.applied is True

    suppression = (
        await db_session.execute(
            select(EmailSuppression).where(
                EmailSuppression.email_address == "bounced-recipient@example.com"
            )
        )
    ).scalar_one()
    assert suppression.reason == "bounce"


@pytest.mark.asyncio
async def test_complained_event_creates_suppression_row(
    client: AsyncClient, db_session: AsyncSession, test_patient
):
    await _sent_message(db_session, test_patient, "re_complained_hook_1")
    raw, headers = _signed_headers(
        {
            "type": "email.complained",
            "data": {"email_id": "re_complained_hook_1", "to": ["complainer@example.com"]},
        }
    )
    resp = await client.post(WEBHOOK, content=raw, headers=headers)
    assert resp.status_code == 200

    suppression = (
        await db_session.execute(
            select(EmailSuppression).where(
                EmailSuppression.email_address == "complainer@example.com"
            )
        )
    ).scalar_one()
    assert suppression.reason == "complaint"


@pytest.mark.asyncio
async def test_suppressed_event_upserts_suppression_row(
    client: AsyncClient, db_session: AsyncSession
):
    raw, headers = _signed_headers(
        {
            "type": "email.suppressed",
            "data": {"email_id": "re_sup_1", "to": ["suppressed@example.com"]},
        }
    )
    resp = await client.post(WEBHOOK, content=raw, headers=headers)
    assert resp.status_code == 200

    suppression = (
        await db_session.execute(
            select(EmailSuppression).where(
                EmailSuppression.email_address == "suppressed@example.com"
            )
        )
    ).scalar_one()
    assert suppression.reason == "bounce"


@pytest.mark.asyncio
async def test_suppression_added_event_upserts_same_as_suppressed(
    client: AsyncClient, db_session: AsyncSession
):
    first_raw, first_headers = _signed_headers(
        {"type": "email.suppressed", "data": {"email_id": "re_sup_2", "to": ["double@example.com"]}}
    )
    await client.post(WEBHOOK, content=first_raw, headers=first_headers)

    second_raw, second_headers = _signed_headers(
        {
            "type": "suppression.added",
            "data": {"email_id": "re_sup_3", "to": ["double@example.com"]},
        }
    )
    resp = await client.post(WEBHOOK, content=second_raw, headers=second_headers)
    assert resp.status_code == 200

    rows = (
        (
            await db_session.execute(
                select(EmailSuppression).where(
                    EmailSuppression.email_address == "double@example.com"
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 1


@pytest.mark.asyncio
async def test_suppression_removed_event_deletes_suppression_row_idempotently(
    client: AsyncClient, db_session: AsyncSession
):
    db_session.add(
        EmailSuppression(
            clinic_id=None,
            provider="resend",
            email_address="removable@example.com",
            reason="bounce",
        )
    )
    await db_session.commit()

    raw, headers = _signed_headers(
        {
            "type": "suppression.removed",
            "data": {"email_id": "re_remove_1", "to": ["removable@example.com"]},
        }
    )
    first = await client.post(WEBHOOK, content=raw, headers=headers)
    assert first.status_code == 200

    remaining = (
        (
            await db_session.execute(
                select(EmailSuppression).where(
                    EmailSuppression.email_address == "removable@example.com"
                )
            )
        )
        .scalars()
        .all()
    )
    assert remaining == []

    # Removing again (a different event_id, same underlying fact) must be a no-op, not an error.
    raw2, headers2 = _signed_headers(
        {
            "type": "suppression.removed",
            "data": {"email_id": "re_remove_2", "to": ["removable@example.com"]},
        }
    )
    second = await client.post(WEBHOOK, content=raw2, headers=headers2)
    assert second.status_code == 200


@pytest.mark.asyncio
async def test_webhook_arriving_before_provider_message_id_persisted_is_saved_unapplied(
    client: AsyncClient, db_session: AsyncSession
):
    raw, headers = _signed_headers(
        {"type": "email.delivered", "data": {"email_id": "re_never_persisted"}}
    )
    resp = await client.post(WEBHOOK, content=raw, headers=headers)
    assert resp.status_code == 200

    event = (
        await db_session.execute(
            select(EmailWebhookEvent).where(EmailWebhookEvent.event_id == headers["svix-id"])
        )
    ).scalar_one()
    assert event.applied is False
    assert event.pending_reason == "communication_message_not_found"
